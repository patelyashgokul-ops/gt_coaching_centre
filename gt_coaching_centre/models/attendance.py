from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .timetable import _serialize

MARKS = [("present", "Present"), ("absent", "Absent"), ("late", "Late"), ("excused", "Excused")]


class Booking(models.Model):
    _inherit = "gt.coaching.booking"

    def write(self, vals):
        if vals.keys() & {"company_id", "kind", "batch_id", "course_id", "subject_id",
                          "faculty_id", "room_id", "start", "end", "state"}:
            self.check_access("write")
            _serialize(self.env)
            if self.env["coaching.register"].sudo().search_count([("booking_id", "in", self.ids)], limit=1):
                raise ValidationError(self.env._("This session already has an attendance register."))
        return super().write(vals)

    def _check_marking(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("gt_coaching_centre.faculty") or self.faculty_id.user_id != self.env.user:
            raise AccessError(self.env._("Only the assigned faculty member can mark this class."))
        if self.kind != "class" or self.state != "scheduled" or self.start > fields.Datetime.now():
            raise ValidationError(self.env._("Choose a scheduled class that has started."))

    def action_attendance(self):
        self._check_marking()
        _serialize(self.env)
        registers = self.env["coaching.register"]
        register = registers.search([("booking_id", "=", self.id)], limit=1)
        if not register:
            periods = self.env["gt.coaching.membership"].sudo().search([
                ("batch_id", "=", self.batch_id.id), ("admission_id", "!=", False),
                ("start", "<=", self.start), "|", ("end", "=", False), ("end", ">", self.start),
            ])
            if not periods:
                raise ValidationError(self.env._("No enrolled students at class start."))
            register = registers.sudo().with_context({}).create({
                "booking_id": self.id,
                "line_ids": [Command.create({
                    "membership_id": m.id, "admission_id": m.admission_id.id,
                    "name": m.student_id.name, "reference": m.admission_id.name,
                }) for m in periods],
            })
        return {"type": "ir.actions.act_window", "name": self.env._("Attendance"),
                "res_model": registers._name, "res_id": register.id, "views": [(False, "form")]}


class Register(models.Model):
    _name = "coaching.register"
    _inherit = "coaching.report.export"
    _description = "Class attendance register"
    _order = "start desc, id desc"
    _rec_name = "booking_id"

    booking_id = fields.Many2one("gt.coaching.booking", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="booking_id.company_id", store=True)
    batch_id = fields.Many2one(related="booking_id.batch_id", store=True)
    start = fields.Datetime(related="booking_id.start", store=True)
    state = fields.Selection([("draft", "Draft"), ("confirmed", "Confirmed")], required=True, default="draft")
    line_ids = fields.One2many("coaching.attendance", "register_id")
    confirmed_by = fields.Many2one("res.users", readonly=True)
    confirmed_at = fields.Datetime(readonly=True)
    _unique_booking = models.Constraint("UNIQUE(booking_id)", "Only one register per session.")

    def _draft(self):
        self.ensure_one()
        self.check_access("write")
        self.booking_id._check_marking()
        _serialize(self.env)
        if self.state != "draft":
            raise ValidationError(self.env._("Confirmed attendance requires a manager correction."))

    def write(self, vals):
        self._draft()
        if set(vals) != {"line_ids"}:
            raise ValidationError(self.env._("Only attendance marks can be edited."))
        for cmd in vals["line_ids"]:
            if cmd[0] != Command.UPDATE or cmd[1] not in self.line_ids.ids:
                raise ValidationError(self.env._("The original roster is fixed."))
        return super().write(vals)

    def action_fill(self, mark=None):
        mark = mark or self.env.context.get("bulk_mark")
        self._draft()
        if mark not in dict(MARKS):
            raise ValidationError(self.env._("Select a valid mark."))
        self.line_ids.filtered(lambda line: not line.mark).write({"mark": mark})
        return True

    def action_confirm(self):
        self._draft()
        if not self.line_ids or any(not line.mark for line in self.line_ids):
            raise ValidationError(self.env._("Mark every student before confirming."))
        super().write({"state": "confirmed", "confirmed_by": self.env.uid, "confirmed_at": fields.Datetime.now()})
        self.line_ids.invalidate_model(["rate"])
        return True


class Attendance(models.Model):
    _name = "coaching.attendance"
    _inherit = "coaching.report.export"
    _description = "Student attendance"
    _order = "start desc, name, id"

    register_id = fields.Many2one("coaching.register", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="register_id.company_id", store=True)
    start = fields.Datetime(related="register_id.start", store=True)
    batch_id = fields.Many2one(related="register_id.batch_id", store=True)
    membership_id = fields.Many2one("gt.coaching.membership", required=True, ondelete="restrict",
                                     groups="gt_coaching_centre.manager")
    admission_id = fields.Many2one("coaching.admission", required=True, ondelete="restrict", index=True,
                                    groups="gt_coaching_centre.manager")
    name = fields.Char(string="Student", required=True)
    reference = fields.Char(string="Admission number", required=True, index=True)
    mark = fields.Selection(MARKS)
    rate = fields.Char(compute="_rate", string="Attendance (visible classes)")
    _one_student = models.Constraint("UNIQUE(register_id, admission_id)", "Duplicate attendance for this admission.")

    @api.depends_context("uid")
    def _rate(self):
        # Apply the caller's session rules before reading restricted admission IDs.
        groups = self.search([
            ("reference", "in", self.mapped("reference")),
            ("register_id.state", "=", "confirmed"), ("register_id.booking_id.state", "=", "scheduled"),
            ("mark", "in", ["present", "late", "absent"]),
        ]).sudo().grouped("admission_id")
        rates = {
            admission: f"{100 * sum(r.mark != 'absent' for r in rows) / len(rows):.2f}%"
            for admission, rows in groups.items()
        }
        for line in self:
            line.rate = rates.get(line.sudo().admission_id, self.env._("N/A"))

    def write(self, vals):
        self.check_access("write")
        if set(vals) != {"mark"}:
            raise ValidationError(self.env._("Only attendance marks can be edited."))
        for register in self.register_id:
            register._draft()
        return super().write(vals)

    def action_correct(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("gt_coaching_centre.manager"):
            raise AccessError(self.env._("A Centre Manager is required."))
        return {"type": "ir.actions.act_window", "name": self.env._("Correct attendance"),
                "res_model": "coaching.attendance.correction", "views": [(False, "form")],
                "target": "new", "context": {"default_line_id": self.id}}

    def _correct(self, mark, reason):
        self.action_correct()
        _serialize(self.env)
        if (self.register_id.state != "confirmed" or mark not in dict(MARKS)
                or self.mark == mark or not (reason or "").strip()):
            raise ValidationError(self.env._("Enter a different confirmed mark and a correction reason."))
        self.env["coaching.attendance.event"].sudo().with_context({}).create({
            "line_id": self.id, "before": self.mark, "after": mark, "reason": reason.strip(),
            "actor_id": self.env.uid,
        })
        super(Attendance, self.sudo()).write({"mark": mark})
        self.invalidate_model(["rate"])


class Correction(models.TransientModel):
    _name = "coaching.attendance.correction"
    _inherit = "coaching.report.export"
    _description = "Correct confirmed attendance"

    line_id = fields.Many2one("coaching.attendance", required=True, readonly=True)
    mark = fields.Selection(MARKS, required=True)
    reason = fields.Char(required=True)

    def action_apply(self):
        self.ensure_one()
        self.check_access("read")
        self.line_id._correct(self.mark, self.reason)
        return {"type": "ir.actions.act_window_close"}


class Event(models.Model):
    _name = "coaching.attendance.event"
    _inherit = "coaching.report.export"
    _description = "Attendance correction history"
    _order = "id desc"

    line_id = fields.Many2one("coaching.attendance", required=True, ondelete="restrict")
    register_id = fields.Many2one(related="line_id.register_id")
    before = fields.Selection(MARKS, required=True)
    after = fields.Selection(MARKS, required=True)
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    reason = fields.Char(required=True)


class AttendanceReport(models.AbstractModel):
    _name = "report.gt_coaching_centre.attendance_history"
    _description = "Attendance history report"

    def _get_report_values(self, docids, data=None):
        docs = self.env["coaching.attendance"].browse(docids)
        docs.check_access("read")
        if any(d.register_id.state != "confirmed" or d.register_id.booking_id.state != "scheduled" for d in docs):
            raise ValidationError(self.env._("Select confirmed attendance only."))
        return {"docs": docs, "doc_ids": docs.ids, "doc_model": docs._name}
