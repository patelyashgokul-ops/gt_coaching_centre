import math
import re
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .timetable import _serialize


class TestType(models.Model):
    _name = "coaching.test.type"
    _inherit = "gt.coaching.master"
    _description = "Test type"


class Exam(models.Model):
    _name = "coaching.exam"
    _inherit = "coaching.report.export"
    _description = "Scheduled test"
    _check_company_auto = True
    _order = "start desc, id desc"

    name = fields.Char(string="Test", required=True)
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True)
    type_id = fields.Many2one("coaching.test.type", required=True, ondelete="restrict", check_company=True)
    course_id = fields.Many2one("gt.coaching.course", required=True, ondelete="restrict", check_company=True)
    subject_id = fields.Many2one("gt.coaching.subject", required=True, ondelete="restrict", check_company=True)
    batch_id = fields.Many2one("gt.coaching.batch", required=True, ondelete="restrict", check_company=True)
    faculty_id = fields.Many2one("gt.coaching.faculty", required=True, ondelete="restrict", check_company=True)
    subject_options = fields.Many2many(related="course_id.subject_ids", string="Course subjects")
    faculty_options = fields.Many2many("gt.coaching.faculty", compute="_faculty_options")
    start = fields.Datetime(string="Test time", required=True, index=True)
    maximum = fields.Float(string="Maximum marks", required=True, default=100)
    threshold = fields.Float(string="Pass marks", required=True, default=40)
    state = fields.Selection([("scheduled", "Scheduled"), ("conducted", "Conducted"),
                              ("reviewed", "Reviewed"), ("published", "Published")],
                             required=True, default="scheduled", copy=False)
    result_ids = fields.One2many("coaching.result", "exam_id", readonly=True, copy=False)
    reviewed_by = fields.Many2one("res.users", readonly=True, copy=False)
    reviewed_at = fields.Datetime(readonly=True, copy=False)
    published_by = fields.Many2one("res.users", readonly=True, copy=False)
    published_at = fields.Datetime(readonly=True, copy=False)
    _inputs = {"name", "company_id", "type_id", "course_id", "subject_id", "batch_id",
               "faculty_id", "start", "maximum", "threshold"}

    @api.depends("batch_id.faculty_ids", "faculty_id")
    @api.depends_context("uid")
    def _faculty_options(self):
        coordinator = self.env.user.has_group("gt_coaching_centre.exam")
        for exam in self:
            exam.faculty_options = exam.batch_id.faculty_ids if coordinator else exam.faculty_id

    def _validate_test(self):
        for exam in self:
            if not (math.isfinite(exam.maximum) and exam.maximum > 0 and 0 <= exam.threshold <= exam.maximum):
                raise ValidationError(self.env._("Enter a positive maximum and a pass mark between zero and the maximum."))
            batch, teacher = exam.batch_id, exam.faculty_id
            if not (exam.name.strip() and exam.type_id.active and batch.active and exam.course_id.active
                    and batch.course_id == exam.course_id and batch._covers(exam.start)
                    and exam.subject_id.active and exam.subject_id in exam.course_id.subject_ids
                    and teacher.active and teacher in batch.faculty_ids and exam.subject_id in teacher.subject_ids
                    and teacher.user_id.active and teacher.user_id.has_group("gt_coaching_centre.faculty")):
                raise ValidationError(self.env._("Check the test name, type, batch dates, course, subject and faculty assignment."))

    @api.model_create_multi
    def create(self, vals_list):
        self.browse().check_access("create")
        _serialize(self.env)
        if any(vals.keys() - self._inputs for vals in vals_list):
            raise ValidationError(self.env._("Schedule a new test before entering results."))
        context = {k: v for k, v in self.env.context.items() if not k.startswith("default_") or k[8:] in self._inputs}
        exams = super(Exam, self.with_context(context)).create(vals_list)
        exams._validate_test()
        return exams.with_env(self.env)

    def write(self, vals):
        self.check_access("write")
        _serialize(self.env)
        if vals.keys() - (self._inputs - {"company_id"}) or any(e.state != "scheduled" for e in self):
            raise ValidationError(self.env._("Only scheduled test details can be changed."))
        result = super().write(vals)
        self._validate_test()
        return result

    def _transition(self, expected):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("gt_coaching_centre.exam"):
            raise AccessError(self.env._("An Exam Coordinator is required."))
        _serialize(self.env)
        if self.state != expected:
            raise ValidationError(self.env._("This action is unavailable at the current test stage."))

    def action_conduct(self):
        self._transition("scheduled")
        self._validate_test()
        if self.start > fields.Datetime.now():
            raise ValidationError(self.env._("Wait until the scheduled test time."))
        periods = self.env["gt.coaching.membership"].sudo().search([
            ("batch_id", "=", self.batch_id.id), ("admission_id", "!=", False),
            ("start", "<=", self.start), "|", ("end", "=", False), ("end", ">", self.start),
        ])
        if not periods:
            raise ValidationError(self.env._("No eligible admissions at test time."))
        self.env["coaching.result"].sudo().with_context({}).create([{
            "exam_id": self.id, "membership_id": m.id, "admission_id": m.admission_id.id,
            "name": m.student_id.name, "reference": m.admission_id.name,
        } for m in periods])
        return super().write({"state": "conducted"})

    def _complete(self):
        if not self.result_ids or any(not line.entry for line in self.result_ids):
            raise ValidationError(self.env._("Enter a mark or A for every student."))
        for line in self.result_ids:
            line._normalize_entry(line.entry)

    def action_review(self):
        self._transition("conducted")
        self._complete()
        return super().write({"state": "reviewed", "reviewed_by": self.env.uid, "reviewed_at": fields.Datetime.now()})

    def action_return(self):
        self._transition("reviewed")
        return super().write({"state": "conducted", "reviewed_by": False, "reviewed_at": False})

    def action_publish(self):
        self._transition("reviewed")
        self._complete()
        return super().write({"state": "published", "published_by": self.env.uid, "published_at": fields.Datetime.now()})

    def _assigned(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("gt_coaching_centre.faculty") or self.faculty_id.user_id != self.env.user:
            raise AccessError(self.env._("Only the assigned faculty member can enter marks."))
        if self.state != "conducted":
            raise ValidationError(self.env._("Only conducted tests awaiting review accept marks."))

    def action_marks(self):
        self._assigned()
        return {"type": "ir.actions.act_window", "name": self.name,
                "res_model": "coaching.result", "domain": [("exam_id", "=", self.id)],
                "views": [(self.env.ref("gt_coaching_centre.result_entry").id, "list")]}


class Result(models.Model):
    _name = "coaching.result"
    _inherit = "coaching.report.export"
    _description = "Test result"
    _order = "start desc, name, id"

    exam_id = fields.Many2one("coaching.exam", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="exam_id.company_id", store=True)
    start = fields.Datetime(related="exam_id.start", store=True)
    batch_id = fields.Many2one(related="exam_id.batch_id", store=True)
    subject_id = fields.Many2one(related="exam_id.subject_id", store=True)
    maximum = fields.Float(related="exam_id.maximum")
    threshold = fields.Float(related="exam_id.threshold")
    membership_id = fields.Many2one("gt.coaching.membership", required=True, ondelete="restrict",
                                     groups="gt_coaching_centre.manager")
    admission_id = fields.Many2one("coaching.admission", required=True, index=True, ondelete="restrict",
                                    groups="gt_coaching_centre.manager")
    reference = fields.Char(string="Admission number", required=True)
    name = fields.Char(string="Student", required=True)
    entry = fields.Char(string="Marks or A", help="Leave blank for missing. Enter 0 for zero or A for absent.")
    outcome = fields.Selection([("missing", "Missing"), ("absent", "Absent"), ("pass", "Pass"), ("fail", "Fail")],
                               compute="_compute_score", store=True)
    percentage = fields.Float(string="Numeric percentage", compute="_compute_score", store=True,
                              digits=(16, 2), aggregator=False)
    rate = fields.Char(compute="_compute_rate", string="Percentage")
    _unique_result = models.Constraint("UNIQUE(exam_id, admission_id)", "Only one result per test and admission.")

    def _normalize_entry(self, value):
        if value is None or value is False:
            return False
        text = str(value).strip().upper()
        if not text or text == "A":
            return text or False
        if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", text) or Decimal(text) > Decimal(str(self.maximum)):
            raise ValidationError(self.env._("Enter a mark from zero to the maximum (up to six decimal places), or A."))
        return format(Decimal(text).normalize(), "f")

    @api.depends("entry", "exam_id.maximum", "exam_id.threshold")
    def _compute_score(self):
        for line in self:
            line.percentage = 0
            if not line.entry or line.entry == "A":
                line.outcome = "absent" if line.entry else "missing"
            else:
                mark = Decimal(line.entry)
                line.outcome = "pass" if mark >= Decimal(str(line.threshold)) else "fail"
                line.percentage = float(mark * 100 / Decimal(str(line.maximum)))

    @api.depends("percentage", "outcome")
    def _compute_rate(self):
        for line in self:
            line.rate = f"{line.percentage:.2f}%" if line.outcome in ("pass", "fail") else self.env._("N/A")

    def write(self, vals):
        self.check_access("write")
        if set(vals) != {"entry"}:
            raise ValidationError(self.env._("The original roster and calculated results are protected."))
        if not self:
            return True
        _serialize(self.env)
        for exam in self.exam_id:
            exam._assigned()
        # Validate every target before writing a bulk selection with different maxima.
        entry = self[0]._normalize_entry(vals["entry"])
        for line in self[1:]:
            line._normalize_entry(entry)
        return super().write({"entry": entry})

    def action_correct(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("gt_coaching_centre.manager"):
            raise AccessError(self.env._("Only a Centre Manager can correct published results."))
        if self.exam_id.state != "published":
            raise ValidationError(self.env._("Select a published result."))
        return {"type": "ir.actions.act_window", "name": self.env._("Correct published result"),
                "res_model": "coaching.result.correction", "views": [(False, "form")], "target": "new",
                "context": {"default_result_id": self.id, "default_previous": self.entry}}

    def _correct(self, previous, entry, reason):
        self.action_correct()
        _serialize(self.env)
        mark = self._normalize_entry(entry)
        if previous != self.entry or not mark or mark == self.entry or not (reason or "").strip():
            raise ValidationError(self.env._("Refresh the result, enter a different mark and provide a reason."))
        self.env["coaching.result.event"].sudo().with_context({}).create({
            "result_id": self.id, "actor_id": self.env.uid, "previous": self.entry,
            "replacement": mark, "reason": reason.strip(),
        })
        super(Result, self.sudo()).write({"entry": mark})


class Correction(models.TransientModel):
    _name = "coaching.result.correction"
    _inherit = "coaching.report.export"
    _description = "Correct published result"

    result_id = fields.Many2one("coaching.result", required=True, readonly=True)
    previous = fields.Char(required=True, readonly=True)
    entry = fields.Char(required=True, string="Marks or A")
    reason = fields.Char(required=True)

    def action_apply(self):
        self.ensure_one()
        self.check_access("read")
        self.result_id._correct(self.previous, self.entry, self.reason)
        return {"type": "ir.actions.act_window_close"}


class ResultEvent(models.Model):
    _name = "coaching.result.event"
    _inherit = "coaching.report.export"
    _description = "Published result correction"
    _order = "id desc"

    result_id = fields.Many2one("coaching.result", required=True, ondelete="restrict")
    exam_id = fields.Many2one(related="result_id.exam_id")
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    previous = fields.Char(required=True)
    replacement = fields.Char(required=True)
    reason = fields.Char(required=True)


class ResultsReport(models.AbstractModel):
    _name = "report.gt_coaching_centre.published_results"
    _description = "Published test results"

    def _get_report_values(self, docids, data=None):
        docs = self.env["coaching.result"].browse(docids)
        docs.check_access("read")
        if any(line.exam_id.state != "published" for line in docs):
            raise ValidationError(self.env._("Select published results only."))
        return {"docs": docs, "doc_ids": docs.ids, "doc_model": docs._name}
