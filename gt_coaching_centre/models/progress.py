from collections import Counter
from datetime import datetime, time, timedelta
from statistics import mean

import pytz

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


def _open(record, field):
    record.ensure_one()
    record.check_access("read")
    wizard = record.env["coaching.progress"].with_context(
        {}, allowed_company_ids=record.env.companies.ids
    ).create({field: record.id})
    return wizard._action()


class Admission(models.Model):
    _inherit = "coaching.admission"

    def action_progress(self):
        return _open(self, "admission_id")


class Attendance(models.Model):
    _inherit = "coaching.attendance"

    def action_progress(self):
        return _open(self, "attendance_id")


class Result(models.Model):
    _inherit = "coaching.result"

    def action_progress(self):
        return _open(self, "result_id")


class Remark(models.Model):
    _name = "coaching.progress.remark"
    _inherit = "coaching.report.export"
    _description = "Faculty progress remark"
    _order = "create_date desc, id desc"

    author_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    attendance_id = fields.Many2one("coaching.attendance", ondelete="restrict", index=True)
    result_id = fields.Many2one("coaching.result", ondelete="restrict", index=True)
    company_id = fields.Many2one("res.company", required=True, ondelete="restrict")
    body = fields.Text(required=True)
    _one_source = models.Constraint(
        "CHECK(num_nonnulls(attendance_id, result_id) = 1)", "Select one class or test."
    )


class Progress(models.TransientModel):
    _name = "coaching.progress"
    _inherit = "coaching.report.export"
    _description = "Student progress"

    admission_id = fields.Many2one("coaching.admission", readonly=True, groups="gt_coaching_centre.manager")
    attendance_id = fields.Many2one("coaching.attendance", readonly=True)
    result_id = fields.Many2one("coaching.result", readonly=True)
    date_from = fields.Date(string="From")
    date_to = fields.Date(string="Through")
    subject_id = fields.Many2one("gt.coaching.subject")
    preview = fields.Html(compute="_preview", sanitize=True)
    remark = fields.Text(string="New faculty remark")
    _filters = {"date_from", "date_to", "subject_id", "remark"}

    def _action(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Student Progress"),
                "res_model": self._name, "views": [(False, "form")], "res_id": self.id, "target": "new"}

    def _source(self):
        self.ensure_one()
        manager = self.env.user.has_group("gt_coaching_centre.manager")
        if not manager and not self.env.user.has_group("gt_coaching_centre.faculty"):
            raise AccessError(self.env._("Progress requires a manager or assigned faculty member."))
        admission = self.sudo().admission_id
        att, result = self.attendance_id, self.result_id
        if sum(map(bool, (admission, att, result))) != 1:
            raise ValidationError(self.env._("Open progress from one admission, confirmed class or published result."))
        if admission:
            if not manager:
                raise AccessError(self.env._("Open progress from your own class or test."))
            admission.with_env(self.env).check_access("read")
        else:
            line = att or result
            line.check_access("read")
            if (att and (att.register_id.state != "confirmed" or att.register_id.booking_id.state != "scheduled")
                    or result and result.exam_id.state != "published"):
                raise ValidationError(self.env._("Only confirmed classes and published results are eligible."))
            teacher = att.register_id.booking_id.faculty_id if att else result.exam_id.faculty_id
            if not manager and teacher.user_id != self.env.user:
                raise AccessError(self.env._("Choose a class or test assigned to you."))
            # Faculty never receive access to the admission or private student profile.
            admission = line.sudo().admission_id
        if admission.company_id not in self.env.companies:
            raise AccessError(self.env._("Select an enabled company."))
        return admission

    @api.constrains("admission_id", "attendance_id", "result_id", "date_from", "date_to", "subject_id")
    def _validate(self):
        for wizard in self:
            admission = wizard._source()
            if wizard.date_from and wizard.date_to and wizard.date_from > wizard.date_to:
                raise ValidationError(self.env._("The start date cannot follow the end date."))
            if wizard.subject_id:
                wizard.subject_id.check_access("read")
                if wizard.subject_id.company_id != admission.company_id:
                    raise ValidationError(self.env._("Choose a subject in this company."))

    def write(self, vals):
        if vals.keys() - self._filters:
            raise ValidationError(self.env._("Reopen progress to change the student."))
        return super().write(vals)

    def action_remark(self):
        self.ensure_one()
        self.check_access("write")
        admission = self._source()
        att, result = self.attendance_id, self.result_id
        faculty = att.register_id.booking_id.faculty_id if att else result.exam_id.faculty_id
        if not self.env.user.has_group("gt_coaching_centre.faculty") or faculty.user_id != self.env.user:
            raise AccessError(self.env._("Only the assigned faculty member may add a remark."))
        note = (self.remark or "").strip()
        if not note:
            raise ValidationError(self.env._("Enter a remark."))
        self.env["coaching.progress.remark"].sudo().with_context({}).create({
            "author_id": self.env.uid, "company_id": admission.company_id.id,
            "attendance_id": att.id, "result_id": result.id, "body": note,
        })
        self.remark = False
        self.invalidate_recordset(["preview"])
        return self._action()

    def _data(self):
        self.ensure_one()
        self.check_access("read")
        admission = self._source()
        company = admission.company_id
        zone = pytz.timezone(company.partner_id.tz or "UTC")

        def midnight(day):
            return zone.localize(datetime.combine(day, time.min)).astimezone(pytz.UTC).replace(tzinfo=None)

        def local_day(start):
            return pytz.UTC.localize(start).astimezone(zone).date().isoformat()

        common = [("company_id", "=", company.id), ("reference", "=", admission.name)]
        if self.date_from:
            common.append(("start", ">=", midnight(self.date_from)))
        if self.date_to:
            common.append(("start", "<", midnight(self.date_to + timedelta(days=1))))
        attendance = common + [("register_id.state", "=", "confirmed"),
                               ("register_id.booking_id.state", "=", "scheduled")]
        results = common + [("exam_id.state", "=", "published")]
        # Other roles can grant broader read ACLs than the teaching assignment.
        if not self.env.user.has_group("gt_coaching_centre.manager"):
            attendance.append(("register_id.booking_id.faculty_id.user_id", "=", self.env.uid))
            results.append(("exam_id.faculty_id.user_id", "=", self.env.uid))
        if self.subject_id:
            attendance.append(("register_id.booking_id.subject_id", "=", self.subject_id.id))
            results.append(("subject_id", "=", self.subject_id.id))

        def visible(model, domain):
            # Enforce all record rules before checking the protected admission link.
            rows = self.env[model].search(domain, order="start, id")
            return rows.filtered(lambda row: row.sudo().admission_id == admission)

        classes = visible("coaching.attendance", attendance)
        tests = visible("coaching.result", results)
        remarks = self.env["coaching.progress.remark"].search([
            "|", ("attendance_id", "in", classes.ids), ("result_id", "in", tests.ids),
        ])
        scored = tests.filtered(lambda r: r.outcome in ("pass", "fail"))
        # Only the exact same exam, including its original batch, is comparable.
        averages = {}
        if scored:
            groups = self.env["coaching.result"]._read_group(
                [("exam_id", "in", scored.exam_id.ids), ("outcome", "in", ["pass", "fail"])],
                ["exam_id"], ["percentage:avg", "__count"],
            )
            averages = {exam.id: avg for exam, avg, count in groups if count >= 3}

        def percent(value):
            return self.env._("N/A") if value is None else f"{value:.2f}%"

        def summary(lines, marks):
            counts = Counter(lines.mapped("mark"))
            attended = counts["present"] + counts["late"]
            counted = attended + counts["absent"]
            outcomes = Counter(marks.mapped("outcome"))
            scores = [r.percentage for r in marks if r.outcome in ("pass", "fail")]
            return {
                "attendance": percent(100 * attended / counted if counted else None),
                "attended": attended, "counted": counted, "excused": counts["excused"],
                "class_absent": counts["absent"], "average": percent(mean(scores) if scores else None),
                "passed": outcomes["pass"], "failed": outcomes["fail"], "absent": outcomes["absent"],
            }

        subjects = classes.register_id.booking_id.subject_id | tests.subject_id
        by_subject = classes.grouped(lambda row: row.register_id.booking_id.subject_id)
        by_test = tests.grouped("subject_id")
        by_batch = classes.grouped("batch_id")
        trend, previous = [], None
        for row in tests:
            change = self.env._("N/A")
            if row.outcome in ("pass", "fail"):
                if previous is not None:
                    change = f"{row.percentage - previous:+.2f}"
                previous = row.percentage
            trend.append({"date": local_day(row.start), "test": row.exam_id.name,
                          "batch": row.batch_id.name, "subject": row.subject_id.name, "entry": row.entry,
                          "maximum": f"{row.maximum:g}", "rate": row.rate, "outcome": row.outcome,
                          "change": change, "batch_rate": percent(averages.get(row.exam_id.id))})
        return {
            "student": admission.student_id.name, "reference": admission.name,
            "course": admission.course_id.name, "company": company.with_env(self.env),
            "from": self.date_from, "to": self.date_to, "subject": self.subject_id.name,
            "timezone": zone.zone, "total": summary(classes, tests),
            "batch_rate": percent(mean(averages.values()) if scored and len(averages) == len(scored) else None),
            "subjects": [dict(summary(by_subject.get(s, classes[:0]), by_test.get(s, tests[:0])), name=s.name)
                         for s in subjects.sorted("name")],
            "batches": [dict(summary(lines, tests[:0]), name=batch.name, first=local_day(lines[0].start),
                             last=local_day(lines[-1].start)) for batch, lines in by_batch.items()],
            "trend": trend,
            "remarks": [{"author": note.author_id.name, "text": note.body,
                         "date": local_day((note.attendance_id or note.result_id).start),
                         "subject": (note.attendance_id.register_id.booking_id.subject_id
                                     if note.attendance_id else note.result_id.subject_id).name}
                        for note in remarks],
        }

    @api.depends("date_from", "date_to", "subject_id", "remark")
    @api.depends_context("uid")
    def _preview(self):
        for wizard in self:
            wizard.preview = self.env["ir.qweb"]._render(
                "gt_coaching_centre.progress_content", {"progress": wizard._data()}
            ) if wizard.id else False

    def action_refresh(self):
        self.ensure_one()
        self.check_access("read")
        self._source()
        return self._action()

    def action_print(self):
        self.ensure_one()
        self.check_access("read")
        self._source()
        return self.env.ref("gt_coaching_centre.print_progress").report_action(self)


class ProgressReport(models.AbstractModel):
    _name = "report.gt_coaching_centre.student_progress"
    _description = "Student progress PDF"

    def _get_report_values(self, docids, data=None):
        wizard = self.env["coaching.progress"].browse(docids)
        wizard.ensure_one()
        return {"docs": wizard, "doc_ids": wizard.ids, "doc_model": wizard._name, "progress": wizard._data()}
