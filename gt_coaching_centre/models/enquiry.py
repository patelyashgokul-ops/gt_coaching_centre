from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .student import _digits
from .timetable import _serialize


class Source(models.Model):
    _name = "gt.coaching.source"
    _inherit = "gt.coaching.master"
    _description = "Enquiry source"


class Settings(models.Model):
    _inherit = "gt.coaching.settings"

    @api.model
    def _initialize_companies(self, companies):
        super()._initialize_companies(companies)
        sources = self.env["gt.coaching.source"].with_context(active_test=False)
        for company in companies:
            if not sources.search_count([("company_id", "=", company.id)], limit=1):
                sources.create([{"company_id": company.id, "name": name, "code": code}
                                for code, name in (("VISIT", "Walk-in"), ("CALL", "Phone"), ("REF", "Referral"))])


class Enquiry(models.Model):
    _name = "gt.coaching.enquiry"
    _inherit = "coaching.report.export"
    _description = "Student enquiry"
    _check_company_auto = True
    _order = "followup_at, id desc"
    # Match the first page of the company and assigned-counsellor queues.
    _company_queue_idx = models.Index("(company_id, followup_at, id DESC)")
    _counselor_queue_idx = models.Index("(company_id, counselor_id, followup_at, id DESC)")

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    name = fields.Char(string="Prospective student", required=True)
    phone = fields.Char(required=True)
    phone_key = fields.Char(compute="_compute_phone_key", store=True, index=True)
    email = fields.Char()
    duplicate = fields.Boolean(compute="_compute_duplicate")
    source_id = fields.Many2one("gt.coaching.source", required=True, ondelete="restrict", check_company=True)
    course_id = fields.Many2one("gt.coaching.course", required=True, ondelete="restrict", check_company=True)
    counselor_id = fields.Many2one(
        "res.users", string="Counsellor", required=True, check_company=True, index=True, ondelete="restrict",
        default=lambda self: self.env.user if self.env.user.has_group("gt_coaching_centre.counselor") else False,
        domain=[("share", "=", False)],
    )
    stage = fields.Selection([
        ("new", "New"), ("contacted", "Contacted"), ("interested", "Interested"),
        ("converted", "Converted"), ("lost", "Lost"),
    ], required=True, default="new", group_expand=True, index=True)
    lost_reason = fields.Text()
    followup_at = fields.Datetime(string="Next follow-up", index=True)
    note = fields.Text(string="Counselling notes")
    history_ids = fields.One2many("gt.coaching.enquiry.event", "enquiry_id", readonly=True)
    demo_ids = fields.One2many("gt.coaching.demo", "enquiry_id", readonly=True)

    @api.depends("phone")
    def _compute_phone_key(self):
        for record in self:
            record.phone_key = _digits(record.phone)

    @api.depends("phone", "company_id")
    def _compute_duplicate(self):
        for record in self:
            key = _digits(record.phone)
            record.duplicate = bool(key and self.search_count([
                ("company_id", "=", record.company_id.id), ("phone_key", "=", key),
                ("id", "!=", record._origin.id or 0),
            ], limit=1))

    @api.constrains("name", "phone", "course_id", "source_id", "counselor_id", "company_id")
    def _check_details(self):
        for record in self:
            owner = record.counselor_id
            if not (record.name or "").strip() or not _digits(record.phone):
                raise ValidationError(self.env._("Enter a student name and phone number."))
            if not record.course_id.active or not record.source_id.active:
                raise ValidationError(self.env._("Select an active course and enquiry source."))
            if not owner.active or owner.share or not owner.has_group("gt_coaching_centre.counselor"):
                raise ValidationError(self.env._("Assign an active internal Counsellor."))

    def _log_event(self, summary):
        self.ensure_one()
        self.env["gt.coaching.enquiry.event"].sudo().with_context({}).create({
            "enquiry_id": self.id, "actor_id": self.env.uid, "summary": summary,
        })

    def _snapshot(self):
        self.ensure_one()
        return self.env._(
            "Stage %(stage)s • Counsellor %(owner)s • Next follow-up (UTC) %(date)s",
            stage=self.stage, owner=self.counselor_id.name, date=self.followup_at or "—",
        ) + "\n" + (self.note or "") + ("\n" + self.lost_reason if self.lost_reason else "")

    @api.model_create_multi
    def create(self, vals_list):
        self.browse().check_access("create")
        for vals in vals_list:
            if vals.keys() & {"history_ids", "demo_ids"}:
                raise ValidationError(self.env._("Save the enquiry before scheduling a demo."))
        records = super().create(vals_list)
        for record in records:
            if record.stage != "new" or record.lost_reason:
                raise ValidationError(self.env._("Start with a new enquiry."))
            record._log_event(record._snapshot())
        return records

    def write(self, vals):
        self.check_access("write")
        if vals.keys() & {"company_id", "demo_ids", "history_ids"}:
            raise ValidationError(self.env._("The company and linked history cannot be reassigned."))
        _serialize(self.env)
        manager = self.env.user.has_group("gt_coaching_centre.manager")
        for record in self:
            if record.stage in ("converted", "lost") or vals.get("stage") == "converted":
                raise ValidationError(self.env._("Closed enquiries are locked. Only an admission can convert an enquiry."))
            if not manager and vals.get("counselor_id", record.counselor_id.id) != record.counselor_id.id:
                raise AccessError(self.env._("Only a Centre Manager can reassign an enquiry."))
            if vals.get("course_id", record.course_id.id) != record.course_id.id and record.demo_ids:
                raise ValidationError(self.env._("Keep the original course once a demo has been recorded."))
            if vals.get("stage") == "lost":
                if any(d.state == "scheduled" for d in record.demo_ids):
                    raise ValidationError(self.env._("Cancel or complete the scheduled demo first."))
                if not (vals.get("lost_reason") or "").strip():
                    raise ValidationError(self.env._("Enter the reason for losing this enquiry."))
                vals = dict(vals, followup_at=False)
            elif vals.get("lost_reason"):
                raise ValidationError(self.env._("A loss reason belongs to a lost enquiry."))
        result = super().write(vals)
        for record in self:
            record._log_event(record._snapshot())
        return result

    def action_complete_followup(self):
        self.ensure_one()
        self.check_access("write")
        if not self.followup_at or self.stage in ("lost", "converted"):
            raise ValidationError(self.env._("Select an open enquiry with a scheduled follow-up."))
        scheduled = self.followup_at
        self.write({"followup_at": False, "stage": "contacted" if self.stage == "new" else self.stage})
        self._log_event(self.env._("Completed follow-up scheduled for %s UTC.", scheduled))

    def action_reopen(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("gt_coaching_centre.manager"):
            raise AccessError(self.env._("Only a Centre Manager can reopen an enquiry."))
        _serialize(self.env)
        if self.stage != "lost":
            raise ValidationError(self.env._("Only a lost enquiry can be reopened."))
        super().write({"stage": "new", "lost_reason": False})
        self._log_event(self.env._("Reopened by manager. ") + self._snapshot())

    def action_schedule_demo(self):
        self.ensure_one()
        self.check_access("write")
        if self.stage in ("lost", "converted"):
            raise ValidationError(self.env._("Select an open enquiry."))
        return {"type": "ir.actions.act_window", "name": self.env._("Schedule demo"),
                "res_model": "gt.coaching.demo", "views": [(False, "form")],
                "context": {"default_enquiry_id": self.id}}

    def _mark_converted(self, number):
        self.ensure_one()
        self.check_access("write")
        if self.stage != "interested":
            raise ValidationError(self.env._("Only an interested enquiry can be converted."))
        super().write({"stage": "converted", "followup_at": False})
        self._log_event(self.env._("Admission %s confirmed.", number))

    def action_review_conversion(self):
        self.ensure_one()
        self.check_access("read")
        if self.stage != "interested":
            raise ValidationError(self.env._("Review conversion for an interested prospect."))
        view = self.env.ref("gt_coaching_centre.view_conversion_review")
        return {"type": "ir.actions.act_window", "name": self.env._("Conversion review"),
                "res_model": self._name, "res_id": self.id, "views": [(view.id, "form")], "target": "new"}


class EnquiryEvent(models.Model):
    _name = "gt.coaching.enquiry.event"
    _inherit = "coaching.report.export"
    _description = "Enquiry history"
    _order = "id desc"
    _rec_name = "summary"

    enquiry_id = fields.Many2one("gt.coaching.enquiry", required=True, index=True, ondelete="restrict")
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    summary = fields.Text(required=True)


class Demo(models.Model):
    _name = "gt.coaching.demo"
    _inherit = "coaching.report.export"
    _description = "Enquiry demo"
    _order = "start desc, id desc"
    _check_company_auto = True
    _rec_name = "enquiry_id"

    enquiry_id = fields.Many2one("gt.coaching.enquiry", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="enquiry_id.company_id", store=True, index=True)
    course_id = fields.Many2one(related="enquiry_id.course_id")
    subject_id = fields.Many2one("gt.coaching.subject", required=True, ondelete="restrict", check_company=True)
    faculty_id = fields.Many2one("gt.coaching.faculty", required=True, ondelete="restrict", check_company=True)
    room_id = fields.Many2one("gt.coaching.room", required=True, ondelete="restrict", check_company=True)
    start = fields.Datetime(required=True)
    end = fields.Datetime(required=True)
    state = fields.Selection([
        ("scheduled", "Scheduled"), ("attended", "Attended"), ("absent", "Absent"), ("cancelled", "Cancelled"),
    ], default="scheduled", required=True)
    feedback = fields.Text()
    change_reason = fields.Char(string="Reason for rescheduling or cancellation")
    booking_id = fields.Many2one("gt.coaching.booking", ondelete="restrict", copy=False, readonly=True,
                                  groups="base.group_system")
    _one_booking = models.Constraint("UNIQUE(booking_id)", "A reservation can belong to only one demo.")
    _schedule_fields = {"subject_id", "faculty_id", "room_id", "start", "end"}

    def _reservation_values(self):
        self.ensure_one()
        return {
            "kind": "demo", "company_id": self.enquiry_id.company_id.id, "course_id": self.course_id.id,
            "subject_id": self.subject_id.id, "faculty_id": self.faculty_id.id, "room_id": self.room_id.id,
            "start": self.start, "end": self.end, "batch_id": False,
            "state": "cancelled" if self.state == "cancelled" else "scheduled",
        }

    def _summary(self):
        self.ensure_one()
        return self.env._(
            "%(state)s • %(start)s to %(end)s UTC • %(teacher)s • %(room)s • %(subject)s",
            state=self.state, start=self.start, end=self.end, teacher=self.faculty_id.name,
            room=self.room_id.name, subject=self.subject_id.name,
        )

    def _check_open(self):
        for demo in self:
            demo.enquiry_id.check_access("write")
            if demo.enquiry_id.stage in ("lost", "converted"):
                raise ValidationError(self.env._("This enquiry is closed."))

    @api.model_create_multi
    def create(self, vals_list):
        self.browse().check_access("create")
        _serialize(self.env)
        for vals in vals_list:
            if vals.keys() - (self._schedule_fields | {"enquiry_id", "state", "feedback", "change_reason"}):
                raise ValidationError(self.env._("Enter the enquiry and demo schedule only."))
        demos = super().create(vals_list)
        demos._check_open()
        for demo in demos:
            if demo.state != "scheduled" or demo.sudo().booking_id or demo.change_reason or demo.feedback:
                raise ValidationError(self.env._("Schedule the demo before recording an outcome."))
            # Only fixed scheduling values cross this boundary. No contact information is copied.
            slot = self.env["gt.coaching.booking"].sudo().with_context({}).create(demo._reservation_values())
            super(Demo, demo.sudo()).write({"booking_id": slot.id})
            demo.enquiry_id._log_event(demo._summary())
        return demos

    def write(self, vals):
        self.check_access("write")
        if vals.keys() - (self._schedule_fields | {"state", "feedback", "change_reason"}):
            raise ValidationError(self.env._("The enquiry and reservation link cannot be changed."))
        _serialize(self.env)
        self._check_open()
        reason = (vals.get("change_reason") or "").strip()
        for demo in self:
            old = demo._summary()
            if demo.state != "scheduled" and set(vals) != {"feedback"}:
                raise ValidationError(self.env._("A completed or cancelled demo cannot be rescheduled."))
            if demo.state == "cancelled":
                raise ValidationError(self.env._("Cancelled demos are retained for history."))
            moving = bool(self._schedule_fields & vals.keys())
            state = vals.get("state", demo.state)
            if moving and state != "scheduled":
                raise ValidationError(self.env._("Save a new schedule separately from the outcome."))
            if (moving or state == "cancelled") and not reason:
                raise ValidationError(self.env._("Provide a reason for rescheduling or cancellation."))
            if state in ("attended", "absent") and demo.end > fields.Datetime.now():
                raise ValidationError(self.env._("Wait until the demo ends to record attendance."))
            if state == "scheduled" and vals.get("feedback"):
                raise ValidationError(self.env._("Record feedback with the demo outcome."))
            super(Demo, demo).write(dict(vals, change_reason=False))
            if moving or state == "cancelled":
                slot = demo.sudo().booking_id.with_context({})
                super(ManagedBooking, slot).write(demo._reservation_values())
            demo.enquiry_id._log_event("\n".join(filter(None, (old, demo._summary(), reason, demo.feedback))))
        return True


class ManagedBooking(models.Model):
    _inherit = "gt.coaching.booking"

    def write(self, vals):
        self.check_access("write")
        if self.env["gt.coaching.demo"].sudo().search_count([("booking_id", "in", self.ids)], limit=1):
            raise ValidationError(self.env._("Change an enquiry demo from its demo form to retain the reason and history."))
        return super().write(vals)
