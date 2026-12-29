import math

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class Master(models.AbstractModel):
    _name = "gt.coaching.master"
    _inherit = "coaching.report.export"
    _description = "Coaching master data"
    _order = "name, id"
    _check_company_auto = True

    name = fields.Char(required=True)
    code = fields.Char(required=True, copy=False)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company,
                                 index=True, ondelete="restrict")
    active = fields.Boolean(default=True)
    _unique_code = models.Constraint(
        "UNIQUE(company_id, code)", "This code already exists in this company, including archived records."
    )

    @api.model
    def _normalize(self, vals):
        vals = dict(vals)
        for key in ("name", "code"):
            if key in vals:
                value = (vals[key] or "").strip()
                if not value:
                    raise ValidationError(self.env._("Enter a name and a code."))
                vals[key] = value.upper() if key == "code" else value
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        defaults = self.default_get(["name", "code"])
        return super().create([self._normalize({**defaults, **vals}) for vals in vals_list])

    def write(self, vals):
        if "company_id" in vals and any(r.company_id.id != vals["company_id"] for r in self):
            raise ValidationError(self.env._("Create a separate record for the other company."))
        if "active" in vals and not vals["active"]:
            self.check_access("write")
            self._check_archive()
        return super().write(self._normalize(vals))

    def _check_archive(self):
        """Subclasses protect references from active records."""


class AcademicSession(models.Model):
    _name = "gt.coaching.session"
    _inherit = "gt.coaching.master"
    _description = "Academic session"
    _order = "start_date desc, id"

    start_date = fields.Date(required=True)
    end_date = fields.Date(required=True)
    _dates = models.Constraint("CHECK(end_date >= start_date)", "The session cannot end before it starts.")

    def _check_archive(self):
        if self.env["gt.coaching.settings"].sudo().search_count([("session_id", "in", self.ids)], limit=1):
            raise ValidationError(self.env._("Change the default session in Coaching Settings first."))


class Category(models.Model):
    _name = "gt.coaching.category"
    _inherit = "gt.coaching.master"
    _description = "Course category"

    def _check_archive(self):
        if self.env["gt.coaching.course"].search_count([("category_id", "in", self.ids), ("active", "=", True)], limit=1):
            raise ValidationError(self.env._("Reassign or archive the active courses in this category first."))


class Subject(models.Model):
    _name = "gt.coaching.subject"
    _inherit = "gt.coaching.master"
    _description = "Subject"

    def _check_archive(self):
        if self.env["gt.coaching.course"].search_count([("subject_ids", "in", self.ids), ("active", "=", True)], limit=1):
            raise ValidationError(self.env._("Remove this subject from active courses before archiving it."))


class Course(models.Model):
    _name = "gt.coaching.course"
    _inherit = "gt.coaching.master"
    _description = "Course"

    category_id = fields.Many2one("gt.coaching.category", required=True, ondelete="restrict", check_company=True)
    subject_ids = fields.Many2many("gt.coaching.subject", check_company=True)
    duration_months = fields.Integer(required=True, default=1)
    currency_id = fields.Many2one(related="company_id.currency_id")
    standard_fee = fields.Monetary(
        required=True, default=0, groups="gt_coaching_centre.manager,gt_coaching_centre.finance"
    )
    _duration = models.Constraint("CHECK(duration_months > 0)", "Enter a positive duration in months.")
    _fee = models.Constraint(
        "CHECK(standard_fee >= 0 AND standard_fee < 'Infinity'::numeric)", "Enter a finite, nonnegative standard fee."
    )

    @api.model
    def _normalize(self, vals):
        vals = super()._normalize(vals)
        # Validate before integer conversion or currency rounding can hide invalid input.
        try:
            if "duration_months" in vals and not float(vals["duration_months"]).is_integer():
                raise ValidationError(self.env._("Use whole months for the course duration."))
            if "standard_fee" in vals:
                fee = float(vals["standard_fee"])
                if not math.isfinite(fee) or fee < 0:
                    raise ValidationError(self.env._("Enter a finite, nonnegative standard fee."))
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValidationError(self.env._("Enter a numeric duration and fee.")) from exc
        return vals

    @api.constrains("active", "category_id", "subject_ids")
    def _check_active_references(self):
        for course in self.with_context(active_test=False):
            if course.active and (not course.category_id.active or any(not s.active for s in course.subject_ids)):
                raise ValidationError(self.env._("Use an active category and active subjects."))
