from odoo import fields, models
from odoo.exceptions import AccessError, ValidationError


def _values(env, model, docids):
    records = env[model].browse(docids)
    records.check_access("read")
    return {"docs": records, "doc_ids": records.ids, "doc_model": model,
            "printed": fields.Date.context_today(records)}


class AdmissionConfirmation(models.AbstractModel):
    _name = "report.gt_coaching_centre.admission_confirmation"
    _description = "Admission confirmation"

    def _get_report_values(self, docids, data=None):
        values = _values(self.env, "coaching.admission", docids)
        if any(not row.confirmed_at or row.state == "cancelled" for row in values["docs"]):
            raise ValidationError(self.env._("Select confirmed, non-cancelled admissions."))
        return values


class StudentInformation(models.AbstractModel):
    _name = "report.gt_coaching_centre.student_information"
    _description = "Student information"

    def _get_report_values(self, docids, data=None):
        return _values(self.env, "coaching.student", docids)


class BatchList(models.AbstractModel):
    _name = "report.gt_coaching_centre.batch_list"
    _description = "Current batch list"

    def _get_report_values(self, docids, data=None):
        if not self.env.user.has_group("gt_coaching_centre.manager"):
            raise AccessError(self.env._("Only Centre Managers can print batch lists."))
        values = _values(self.env, "gt.coaching.batch", docids)
        now = fields.Datetime.now()
        periods = self.env["gt.coaching.membership"].search([
            ("batch_id", "in", values["doc_ids"]), ("start", "<=", now),
            "|", ("end", "=", False), ("end", ">", now),
        ], order="start, id")
        values["rosters"] = periods.grouped("batch_id")
        return values


class Timetable(models.AbstractModel):
    _name = "report.gt_coaching_centre.class_timetable"
    _description = "Timetable"

    def _get_report_values(self, docids, data=None):
        values = _values(self.env, "gt.coaching.booking", docids)
        values["docs"] = values["docs"].sorted("start")
        return values
