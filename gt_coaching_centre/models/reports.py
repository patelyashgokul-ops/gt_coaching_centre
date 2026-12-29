from odoo import fields, models
from odoo.exceptions import AccessError, ValidationError


class ReportExport(models.AbstractModel):
    _name = "coaching.report.export"
    _description = "Access checks for coaching exports"

    def _export_rows(self, fields, *, _is_toplevel_call=True):
        # Also protect ID-only exports, which need not fetch a normal field.
        self.check_access("read")
        for path in fields:
            if path and path[0] not in ("id", ".id"):
                name = path[0].split("@")[0].split(".")[0]
                self.check_field_access(self._fields[name], "read")
        return super()._export_rows(fields, _is_toplevel_call=_is_toplevel_call)


class AdmissionExport(models.Model):
    _name = "coaching.admission"
    _inherit = ["coaching.admission", "coaching.report.export"]

    # Counts remain comparable when several company currencies are enabled.
    agreed_fee = fields.Monetary(aggregator=False)


class StudentExport(models.Model):
    _name = "coaching.student"
    _inherit = ["coaching.student", "coaching.report.export"]


class BatchExport(models.Model):
    _name = "gt.coaching.batch"
    _inherit = ["gt.coaching.batch", "coaching.report.export"]


class BookingExport(models.Model):
    _name = "gt.coaching.booking"
    _inherit = ["gt.coaching.booking", "coaching.report.export"]


class EnquiryExport(models.Model):
    _name = "gt.coaching.enquiry"
    _inherit = ["gt.coaching.enquiry", "coaching.report.export"]


class PlanExport(models.Model):
    _name = "coaching.fee.plan"
    _inherit = ["coaching.fee.plan", "coaching.report.export"]


class InstallmentExport(models.Model):
    _name = "coaching.installment"
    _inherit = ["coaching.installment", "coaching.report.export"]


class AttendanceExport(models.Model):
    _name = "coaching.attendance"
    _inherit = ["coaching.attendance", "coaching.report.export"]


class ResultExport(models.Model):
    _name = "coaching.result"
    _inherit = ["coaching.result", "coaching.report.export"]


class TransferExport(models.Model):
    _name = "coaching.transfer"
    _inherit = ["coaching.transfer", "coaching.report.export"]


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
