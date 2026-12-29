from odoo import api, fields, models
from odoo.exceptions import ValidationError


class CoachingSettings(models.Model):
    _name = "gt.coaching.settings"
    _inherit = "coaching.report.export"
    _description = "Coaching settings"
    _rec_name = "company_id"
    _check_company_auto = True

    company_id = fields.Many2one("res.company", required=True, readonly=True, ondelete="cascade")
    session_id = fields.Many2one("gt.coaching.session", string="Default academic session",
                                 check_company=True, ondelete="restrict")
    _company = models.Constraint("UNIQUE(company_id)", "Settings already exist for this company.")

    @api.constrains("session_id")
    def _check_session(self):
        for config in self:
            if config.session_id and not config.session_id.active:
                raise ValidationError(self.env._("Choose an active academic session."))

    def write(self, vals):
        if "company_id" in vals:
            raise ValidationError(self.env._("Settings cannot be transferred between companies."))
        return super().write(vals)

    @api.model
    def _initialize_companies(self, companies):
        # Called during data loading and when a company is created. Idempotent on upgrade.
        for company in companies:
            if not self.search_count([("company_id", "=", company.id)]):
                self.create({"company_id": company.id})
            sequences = self.env["ir.sequence"].with_context(active_test=False)
            for kind, name, prefix in (
                ("student", "Coaching student", "STU/"),
                ("admission", "Coaching admission", "ADM/"),
            ):
                code = "gt.coaching." + kind
                if not sequences.search_count([("company_id", "=", company.id), ("code", "=", code)]):
                    sequences.create({"company_id": company.id, "name": name, "code": code,
                                      "prefix": prefix, "padding": 5})

    @api.model
    def _initialize_defaults(self):
        self._initialize_companies(self.env["res.company"].with_context(active_test=False).search([]))


class Company(models.Model):
    _inherit = "res.company"

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        self.env["gt.coaching.settings"].sudo()._initialize_companies(companies)
        return companies
