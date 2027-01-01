import math
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .timetable import _serialize


class Handoff(models.Model):
    _name = "gt.coaching.handoff"
    _inherit = "coaching.report.export"
    _description = "Admission handoff"
    _order = "id desc"

    enquiry_id = fields.Many2one("gt.coaching.enquiry", required=True, ondelete="restrict",
                                 groups="gt_coaching_centre.manager")
    demo_id = fields.Many2one("gt.coaching.demo", ondelete="restrict", groups="gt_coaching_centre.manager")
    company_id = fields.Many2one(related="enquiry_id.company_id", store=True, groups="base.group_user")
    name = fields.Char(related="enquiry_id.name", groups="base.group_user")
    phone = fields.Char(related="enquiry_id.phone", groups="base.group_user")
    course_id = fields.Many2one(related="enquiry_id.course_id", groups="base.group_user")
    attended_at = fields.Datetime(related="demo_id.start", groups="base.group_user")
    _unique_source = models.Constraint("UNIQUE(enquiry_id)", "This enquiry already has a handoff.")

    def action_draft(self):
        self.ensure_one()
        self.check_access("read")
        existing = self.env["coaching.admission"].search([("handoff_id", "=", self.id), "|", ("state", "!=", "cancelled"), ("confirmed_at", "!=", False)], limit=1)
        return {"type": "ir.actions.act_window", "name": self.env._("Admission"),
                "res_model": "coaching.admission", "views": [(False, "form")],
                "res_id": existing.id or False,
                "context": {"default_handoff_id": self.id, "default_company_id": self.company_id.id,
                            "default_course_id": self.course_id.id}}


class Enquiry(models.Model):
    _inherit = "gt.coaching.enquiry"

    def _handoff(self, demo=None):
        self.ensure_one()
        self.check_access("write")
        _serialize(self.env)
        if self.stage != "interested" or any(d.state == "scheduled" for d in self.demo_ids):
            raise ValidationError(self.env._("Select an interested enquiry and resolve any scheduled demos first."))
        if demo and (demo.enquiry_id != self or demo.state != "attended"):
            raise ValidationError(self.env._("Only an attended demo can be handed to reception."))
        model = self.env["gt.coaching.handoff"].sudo().with_context({})
        existing = model.search([("enquiry_id", "=", self.id)])
        if not existing:
            model.create({"enquiry_id": self.id, "demo_id": demo.id if demo else False})
            self._log_event(self.env._("Sent to reception for admission."))
        elif existing.demo_id.id != (demo.id if demo else False):
            raise ValidationError(self.env._("An admission handoff already exists for this enquiry."))
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"message": self.env._("Available in Admission Handoffs."), "type": "success"}}

    def action_handoff(self):
        return self._handoff()

    def write(self, vals):
        if {"course_id", "name", "phone", "stage"} & vals.keys():
            self.check_access("write")
            _serialize(self.env)
            if self.env["gt.coaching.handoff"].sudo().search_count([("enquiry_id", "in", self.ids)], limit=1):
                raise ValidationError(self.env._("This enquiry has already been sent to reception."))
        return super().write(vals)


class Demo(models.Model):
    _inherit = "gt.coaching.demo"

    def action_handoff(self):
        self.ensure_one()
        self.check_access("read")
        return self.enquiry_id._handoff(self)


class Admission(models.Model):
    _name = "coaching.admission"
    _inherit = "coaching.report.export"
    _description = "Course admission"
    _order = "id desc"
    _check_company_auto = True
    _rec_names_search = ["name", "student_id.name"]

    name = fields.Char(string="Admission ID", required=True, readonly=True, copy=False)
    # Existing drafts already have official numbers. Never infer that from a configurable prefix.
    number_pending = fields.Boolean(readonly=True, copy=False, default=False)
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True, index=True)
    student_id = fields.Many2one("coaching.student", required=True, check_company=True, ondelete="restrict", index=True)
    course_id = fields.Many2one("gt.coaching.course", required=True, check_company=True, ondelete="restrict")
    batch_id = fields.Many2one("gt.coaching.batch", required=True, check_company=True, ondelete="restrict", index=True)
    handoff_id = fields.Many2one("gt.coaching.handoff", check_company=True, ondelete="restrict", copy=False)
    currency_id = fields.Many2one(related="company_id.currency_id")
    agreed_fee = fields.Monetary(required=True, aggregator=False)
    state = fields.Selection([("draft", "Draft"), ("active", "Active"), ("completed", "Completed"),
                              ("cancelled", "Cancelled")], default="draft", required=True, readonly=True)
    confirmed_at = fields.Datetime(readonly=True)
    closed_at = fields.Datetime(readonly=True)
    reason = fields.Char(string="Closure reason", readonly=True)
    membership_ids = fields.One2many("gt.coaching.membership", "admission_id", readonly=True,
                                      groups="gt_coaching_centre.manager")
    event_ids = fields.One2many("coaching.admission.event", "admission_id", readonly=True)
    _number = models.Constraint("UNIQUE(company_id,name)", "Admission ID already used.")
    _source = models.UniqueIndex(
        "(handoff_id) WHERE state != 'cancelled' OR confirmed_at IS NOT NULL",
        "An admission already exists for this enquiry.",
    )
    _active_course = models.UniqueIndex(
        "(company_id,student_id,course_id) WHERE state='active'", "This student is already enrolled on the course."
    )
    _draft_fields = {"student_id", "batch_id", "course_id", "agreed_fee"}

    def _event(self, message):
        self.ensure_one()
        self.env["coaching.admission.event"].sudo().with_context({}).create({
            "admission_id": self.id, "actor_id": self.env.uid, "description": message,
        })

    @api.model
    def _check_fee(self, vals):
        if "agreed_fee" in vals:
            if vals["agreed_fee"] is None or vals["agreed_fee"] is False:
                raise ValidationError(self.env._("Enter the agreed fee."))
            try:
                fee = float(vals["agreed_fee"])
            except (ValueError, TypeError, OverflowError) as exc:
                raise ValidationError(self.env._("Enter a numeric fee.")) from exc
            if not math.isfinite(fee) or fee < 0:
                raise ValidationError(self.env._("Enter a nonnegative agreed fee."))

    def _validate_draft(self):
        for record in self:
            batch = record.batch_id
            if not (record.student_id.active and record.course_id.active and batch.active
                    and batch.course_id == record.course_id):
                raise ValidationError(self.env._("Choose an active student and a matching active course and batch."))
            if not batch._covers(fields.Datetime.now()):
                raise ValidationError(self.env._("The current date must be within the batch dates."))
            if batch.available <= 0:
                raise ValidationError(self.env._("No seats remain in this batch."))
            if self.search_count([("student_id", "=", record.student_id.id), ("course_id", "=", record.course_id.id),
                                  ("state", "=", "active")], limit=1):
                raise ValidationError(self.env._("The student already has an active admission for this course."))
            if record.handoff_id:
                source = record.handoff_id.sudo()
                if (source.course_id != record.course_id or source.enquiry_id.stage != "interested"
                        or (source.demo_id and source.demo_id.state != "attended")
                        or any(d.state == "scheduled" for d in source.enquiry_id.demo_ids)):
                    raise ValidationError(self.env._("Review the enquiry, course and demo before admission."))

    @api.model_create_multi
    def create(self, vals_list):
        self.browse().check_access("create")
        _serialize(self.env)
        prepared = []
        for incoming in vals_list:
            if incoming.keys() - (self._draft_fields | {"company_id", "handoff_id"}):
                raise ValidationError(self.env._("Create a draft using admission details only."))
            vals = {**self.default_get(["company_id", "handoff_id", "course_id"]), **incoming}
            if vals["company_id"] not in self.env.companies.ids:
                raise AccessError(self.env._("Select an enabled company."))
            if vals.get("handoff_id") and self.search_count([("handoff_id", "=", vals["handoff_id"]), "|", ("state", "!=", "cancelled"), ("confirmed_at", "!=", False)], limit=1):
                raise ValidationError(self.env._("An admission already exists for this handoff."))
            if "agreed_fee" not in vals:
                raise ValidationError(self.env._("Enter the agreed fee."))
            self._check_fee(vals)
            prepared.append(dict(vals, name=f"DRAFT/{uuid4().hex}", number_pending=True,
                                 state="draft", confirmed_at=False, closed_at=False, reason=False))
        records = super().create(prepared)
        records._validate_draft()
        for record in records:
            record._event(self.env._("Draft created"))
        return records

    def write(self, vals):
        self.check_access("write")
        _serialize(self.env)
        if vals.keys() - self._draft_fields or any(r.state != "draft" for r in self):
            raise ValidationError(self.env._("Only draft admission details can be edited."))
        self._check_fee(vals)
        result = super().write(vals)
        self._validate_draft()
        for record in self:
            record._event(self.env._("Draft updated"))
        return result

    def _manager_lock(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("gt_coaching_centre.manager"):
            raise AccessError(self.env._("A Centre Manager is required."))
        _serialize(self.env)

    def action_confirm(self):
        return self._confirm_at()

    def _confirm_at(self, effective=None):
        # Only the internal demo loader supplies a historical start. Public
        # confirmation always uses server time after acquiring the manager lock.
        self._manager_lock()
        if self.state == "active":
            return True
        if self.state != "draft":
            raise ValidationError(self.env._("Confirm an open draft."))
        self._validate_draft()
        now = fields.Datetime.now()
        if effective is not None:
            if effective > now or not self.batch_id._covers(effective):
                raise ValidationError(self.env._("Check the admission start date."))
            now = effective
        values = {"state": "active", "confirmed_at": now}
        if self.number_pending:
            number = self.env["ir.sequence"].with_company(self.company_id).next_by_code("gt.coaching.admission")
            if not number:
                raise ValidationError(self.env._("Configure the admission sequence."))
            values.update(name=number, number_pending=False)
        super().write(values)
        self.env["gt.coaching.membership"].sudo().with_context({}).create({
            "admission_id": self.id, "student_id": self.student_id.id, "batch_id": self.batch_id.id, "start": now,
        })
        if self.handoff_id:
            lead = self.handoff_id.enquiry_id
            lead._mark_converted(self.name)
        self._event(self.env._("Confirmed in %s", self.batch_id.name))
        return True

    def _close(self, state, reason):
        self._manager_lock()
        if not (reason or "").strip() or self.state not in ("active", "draft") or (state == "completed" and self.state != "active"):
            raise ValidationError(self.env._("Select an eligible admission and enter a closure reason."))
        now = fields.Datetime.now()
        if self.state == "active":
            period = self.membership_ids.filtered(lambda m: not m.end)
            if len(period) != 1:
                raise ValidationError(self.env._("Expected exactly one open membership."))
            period.sudo().write({"end": now})
        super().write({"state": state, "reason": reason.strip(), "closed_at": now})
        self._event("%s · %s" % (state, reason.strip()))

    def _set_transfer_batch(self, batch):
        # The public write path stays draft-only. The transfer service holds the locks.
        self.ensure_one()
        return super().write({"batch_id": batch.id})

    def action_close_dialog(self):
        self._manager_lock()
        return {"type": "ir.actions.act_window", "name": self.env._("Close admission"),
                "res_model": "coaching.admission.close", "views": [(False, "form")], "target": "new",
                "context": {"default_admission_id": self.id}}


class CloseAdmission(models.TransientModel):
    _name = "coaching.admission.close"
    _inherit = "coaching.report.export"
    _description = "Close admission"

    admission_id = fields.Many2one("coaching.admission", required=True, readonly=True)
    outcome = fields.Selection([("completed", "Complete"), ("cancelled", "Cancel")], required=True)
    reason = fields.Char(required=True)

    def action_apply(self):
        self.ensure_one()
        self.check_access("write")
        self.admission_id._close(self.outcome, self.reason)
        return {"type": "ir.actions.act_window_close"}


class AdmissionEvent(models.Model):
    _name = "coaching.admission.event"
    _inherit = "coaching.report.export"
    _description = "Admission history"
    _order = "id desc"
    _rec_name = "description"

    admission_id = fields.Many2one("coaching.admission", required=True, index=True, ondelete="restrict")
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    description = fields.Char(required=True)


class Membership(models.Model):
    _inherit = "gt.coaching.membership"

    admission_id = fields.Many2one("coaching.admission", index=True, ondelete="restrict", check_company=True)
    _open_admission = models.UniqueIndex(
        "(admission_id) WHERE \"end\" IS NULL", "An admission can have only one open membership."
    )

    def _validate_schedule(self):
        super()._validate_schedule()
        for period in self.filtered("admission_id"):
            admission = period.admission_id
            if (period.student_id != admission.student_id or period.batch_id.course_id != admission.course_id
                    or (not period.end and (period.batch_id != admission.batch_id or admission.state != "active"))):
                raise ValidationError(self.env._("Membership and admission details do not match."))


class AdmissionLinks(models.AbstractModel):
    _name = "coaching.admission.links"
    _description = "Linked admissions"

    admission_count = fields.Integer(compute="_compute_admission_count",
                                     groups="gt_coaching_centre.manager,gt_coaching_centre.receptionist")

    def _admission_domain(self):
        self.ensure_one()
        field = "student_id" if self._name == "coaching.student" else "batch_id"
        return [(field, "=", self.id)]

    @api.depends("admission_ids")
    def _compute_admission_count(self):
        for record in self:
            record.admission_count = len(record.admission_ids)

    def action_admissions(self):
        self.ensure_one()
        self.check_access("read")
        self.env["coaching.admission"].check_access("read")
        action = self.env["ir.actions.actions"]._for_xml_id("gt_coaching_centre.action_admissions")
        action["domain"] = self._admission_domain()
        field = action["domain"][0][0]
        action["context"] = {"default_" + field: self.id, "default_company_id": self.company_id.id}
        if field == "batch_id":
            action["context"]["default_course_id"] = self.course_id.id
        return action


class Student(models.Model):
    _name = "coaching.student"
    _inherit = ["coaching.student", "coaching.admission.links"]

    admission_ids = fields.One2many("coaching.admission", "student_id", readonly=True, copy=False,
                                     groups="gt_coaching_centre.manager,gt_coaching_centre.receptionist")

    def write(self, vals):
        if "active" in vals and not vals["active"]:
            self.check_access("write")
            _serialize(self.env)
            if self.env["coaching.admission"].search_count([
                ("student_id", "in", self.ids), ("state", "in", ["draft", "active"]),
            ], limit=1):
                raise ValidationError(self.env._("Close open admissions before archiving this student."))
        return super().write(vals)


class Batch(models.Model):
    _name = "gt.coaching.batch"
    _inherit = ["gt.coaching.batch", "coaching.admission.links"]

    admission_ids = fields.One2many("coaching.admission", "batch_id", readonly=True, copy=False,
                                     groups="gt_coaching_centre.manager,gt_coaching_centre.receptionist")
