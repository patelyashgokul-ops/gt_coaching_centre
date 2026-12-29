import re

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain


def _digits(phone):
    return re.sub(r"\D", "", phone or "")


class Student(models.Model):
    _name = "coaching.student"
    _inherit = "coaching.report.export"
    _description = "Coaching student"
    _check_company_auto = True
    _order = "name, id"
    _rec_names_search = ["name", "code"]

    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="restrict",
                                 default=lambda self: self.env.company)
    code = fields.Char(string="Student ID", required=True, readonly=True, copy=False)
    name = fields.Char(required=True, index=True)
    active = fields.Boolean(default=True)
    photo = fields.Image(max_width=1024, max_height=1024, copy=False)
    phone = fields.Char()
    email = fields.Char()
    guardian_name = fields.Char()
    guardian_relationship = fields.Char()
    guardian_phone = fields.Char()
    education = fields.Text()
    emergency_name = fields.Char(string="Emergency contact")
    emergency_phone = fields.Char()
    partner_id = fields.Many2one(
        "res.partner", string="Linked contact", check_company=True, ondelete="restrict", copy=False,
        help="Select the student's existing individual contact. Do not link a shared payer or guardian.",
    )
    document_ids = fields.One2many("coaching.student.document", "student_id", copy=False)
    phone_key = fields.Char(compute="_compute_phone_keys", store=True, index=True)
    guardian_key = fields.Char(compute="_compute_phone_keys", store=True, index=True)
    duplicate_warning = fields.Char(compute="_compute_duplicate_warning")

    _unique_code = models.Constraint("UNIQUE(company_id, code)", "This student ID is already in use.")
    _unique_partner = models.Constraint(
        "UNIQUE(company_id, partner_id)", "This contact already has a student profile in this company."
    )

    @api.onchange("partner_id")
    def _onchange_partner_id(self):
        if self.partner_id and not self.name:
            self.name = self.partner_id.name

    @api.depends("phone", "guardian_phone")
    def _compute_phone_keys(self):
        for student in self:
            student.phone_key = _digits(student.phone) or False
            student.guardian_key = _digits(student.guardian_phone) or False

    @api.depends("phone", "guardian_phone", "email", "name", "company_id")
    def _compute_duplicate_warning(self):
        for student in self:
            phones = list(filter(None, (_digits(student.phone), _digits(student.guardian_phone))))
            matches = []
            if phones:
                matches.extend([Domain("phone_key", "in", phones), Domain("guardian_key", "in", phones)])
            for field in ("email", "name"):
                value = (student[field] or "").strip()
                if value:
                    matches.append(Domain(field, "=ilike", value.replace("%", r"\%").replace("_", r"\_")))
            domain = (Domain("company_id", "=", student.company_id.id)
                      & Domain("id", "!=", student._origin.id or 0) & Domain.OR(matches))
            found = matches and self.with_context(active_test=False).search_count(domain, limit=1)
            student.duplicate_warning = self.env._(
                "Another profile has a matching name, email or phone. Check existing and archived students "
                "before continuing. Family members may share a phone."
            ) if found else False

    @api.model_create_multi
    def create(self, vals_list):
        self.browse().check_access("create")
        defaults = self.default_get(["company_id", "name"])
        prepared = []
        for vals in vals_list:
            if not (vals.get("name", defaults.get("name")) or "").strip():
                raise ValidationError(self.env._("Enter the student's name."))
            if vals.get("code"):
                raise ValidationError(self.env._("The student ID is assigned automatically."))
            company_id = vals.get("company_id", defaults.get("company_id"))
            if company_id not in self.env.companies.ids:
                raise AccessError(self.env._("Select an enabled company."))
            sequence = self.env["ir.sequence"].search([
                ("company_id", "=", company_id), ("code", "=", "gt.coaching.student"),
            ], limit=2)
            if len(sequence) != 1:
                raise ValidationError(self.env._("Configure one active student sequence for this company."))
            prepared.append(dict(vals, company_id=company_id, code=sequence.next_by_id()))
        return super().create(prepared)

    def write(self, vals):
        self.check_access("write")
        if {"code", "company_id"} & vals.keys():
            raise ValidationError(self.env._("Student ID and company cannot be changed."))
        if "partner_id" in vals and not self.env.user.has_group("gt_coaching_centre.manager"):
            if any(s.partner_id and s.partner_id.id != vals["partner_id"] for s in self):
                raise AccessError(self.env._("Ask a Centre Manager to change an existing contact link."))
        return super().write(vals)

    @api.constrains("name", "phone", "guardian_phone", "email")
    def _check_contact(self):
        for student in self:
            if not (student.name or "").strip():
                raise ValidationError(self.env._("Enter the student's name."))
            if not (_digits(student.phone) or _digits(student.guardian_phone) or (student.email or "").strip()):
                raise ValidationError(self.env._("Enter a phone number, guardian phone or email."))

    @api.constrains("partner_id", "company_id")
    def _check_partner(self):
        for student in self:
            partner = student.partner_id
            if partner:
                partner.check_access("read")
                if (not partner.active or partner.is_company or partner.type != "contact"
                        or (partner.company_id and partner.company_id != student.company_id)):
                    raise ValidationError(self.env._("Select an active individual contact in this company or a shared contact."))

    @api.ondelete(at_uninstall=False)
    def _archive_only(self):
        raise ValidationError(self.env._("Archive the student to keep the profile and documents."))


class StudentDocument(models.Model):
    _name = "coaching.student.document"
    _inherit = "coaching.report.export"
    _description = "Private student document"

    student_id = fields.Many2one("coaching.student", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="student_id.company_id", store=True, index=True)
    name = fields.Char(string="Description", required=True)
    file = fields.Binary(string="Document", required=True, attachment=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "company_id" in vals:
                raise ValidationError(self.env._("The student determines the document company."))
        return super().create(vals_list)

    @api.constrains("name", "file")
    def _check_document(self):
        for doc in self:
            if not (doc.name or "").strip() or not doc.file:
                raise ValidationError(self.env._("Enter a description and attach a file."))

    def write(self, vals):
        if "student_id" in vals or "company_id" in vals:
            raise ValidationError(self.env._("Student documents cannot be reassigned."))
        return super().write(vals)


class Partner(models.Model):
    _inherit = "res.partner"

    @api.constrains("company_id", "is_company", "type")
    def _check_student_links(self):
        for partner in self:
            if not (partner.company_id or partner.is_company or partner.type != "contact"):
                continue
            domain = [("partner_id", "=", partner.id)]
            if not partner.is_company and partner.type == "contact":
                domain.append(("company_id", "!=", partner.company_id.id))
            if self.env["coaching.student"].sudo().with_context(active_test=False).search_count(domain, limit=1):
                raise ValidationError(self.env._("This change would invalidate an existing student contact link."))


def _coaching_file(attachment):
    return (attachment.res_model or "").startswith(("coaching.", "gt.coaching."))


class CoachingAttachment(models.Model):
    _inherit = "ir.attachment"

    @api.constrains("res_model", "res_id", "public", "access_token", "type")
    def _check_coaching_privacy(self):
        for attachment in self:
            if _coaching_file(attachment):
                if not attachment.res_id or attachment.public or attachment.access_token or attachment.type != "binary":
                    raise ValidationError(self.env._("Coaching files must remain private and linked to their record."))

    def write(self, vals):
        if {"res_model", "res_id", "res_field"} & vals.keys():
            if any(_coaching_file(a) for a in self.sudo()):
                raise ValidationError(self.env._("Coaching files cannot be moved to another record."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _protect_coaching_files(self):
        if not self.env.su and any(_coaching_file(a) for a in self):
            raise AccessError(self.env._("Manage coaching files from their linked record."))
