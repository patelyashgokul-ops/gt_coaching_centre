import math

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .timetable import _serialize


def _accountant(env):
    if not (env.user.has_group("gt_coaching_centre.finance")
            and env.user.has_group("account.group_account_invoice")):
        raise AccessError(env._("This action requires both Coaching Accountant and Odoo Invoicing access."))


def _amounts(env, vals, names):
    for key in names:
        if key in vals:
            try:
                value = float(vals[key])
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValidationError(env._("Enter numeric amounts.")) from exc
            if not math.isfinite(value) or value < 0:
                raise ValidationError(env._("Fee amounts must be finite and nonnegative."))


class FeeStructure(models.Model):
    _name = "coaching.fee.structure"
    _inherit = "coaching.report.export"
    _description = "Fee invoicing configuration"
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    product_id = fields.Many2one("product.product", required=True, check_company=True, ondelete="restrict")
    account_id = fields.Many2one("account.account", required=True, check_company=True, ondelete="restrict",
                                 domain=[("account_type", "in", ["income", "income_other"])])
    tax_policy = fields.Selection([("none", "No tax"), ("included", "Price includes sales tax")], required=True)
    tax_id = fields.Many2one("account.tax", check_company=True, ondelete="restrict",
                             domain=[("type_tax_use", "=", "sale"), ("price_include", "=", True)])

    @api.constrains("product_id", "account_id", "tax_policy", "tax_id", "company_id")
    def _validate_config(self):
        for config in self:
            if not config.product_id.active or config.product_id.type != "service":
                raise ValidationError(self.env._("Select an active service product."))
            if (not config.account_id.active or config.account_id.account_type not in ("income", "income_other")
                    or config.company_id not in config.account_id.company_ids):
                raise ValidationError(self.env._("Choose an active income account for this company."))
            tax = config.tax_id
            if (bool(tax) != (config.tax_policy == "included")
                    or (tax and (not tax.active or tax.type_tax_use != "sale" or not tax.price_include
                                 or tax.company_id != config.company_id))):
                raise ValidationError(self.env._("Choose no tax or one active price-included sales tax."))

    @api.model_create_multi
    def create(self, vals_list):
        _accountant(self.env)
        return super().create(vals_list)

    def write(self, vals):
        _accountant(self.env)
        self.check_access("write")
        _serialize(self.env)
        if self.env["coaching.fee.plan"].search_count([("structure_id", "in", self.ids)], limit=1):
            raise ValidationError(self.env._("Create a new structure instead of changing a linked configuration."))
        return super().write(vals)


class FeePlan(models.Model):
    _name = "coaching.fee.plan"
    _inherit = "coaching.report.export"
    _description = "Admission fee plan"
    _check_company_auto = True
    _order = "id desc"

    name = fields.Char(related="admission_id.name", store=True)
    company_id = fields.Many2one(related="admission_id.company_id", store=True, index=True)
    admission_id = fields.Many2one("coaching.admission", required=True, ondelete="restrict", index=True,
                                   groups="gt_coaching_centre.manager", domain=[("state", "=", "active")])
    student_name = fields.Char(related="admission_id.student_id.name")
    admission_state = fields.Selection(related="admission_id.state")
    partner_id = fields.Many2one("res.partner", string="Payer", required=True, check_company=True, ondelete="restrict")
    structure_id = fields.Many2one("coaching.fee.structure", required=True, check_company=True, ondelete="restrict")
    currency_id = fields.Many2one(related="company_id.currency_id")
    course_fee = fields.Monetary(required=True)
    admission_fee = fields.Monetary(required=True, default=0)
    discount = fields.Monetary(required=True, default=0)
    discount_reason = fields.Text(copy=False, groups="gt_coaching_centre.manager")
    gross = fields.Monetary(compute="_totals")
    net = fields.Monetary(compute="_totals")
    approved_by = fields.Many2one("res.users", readonly=True, copy=False, ondelete="restrict")
    approved_at = fields.Datetime(readonly=True, copy=False)
    count = fields.Integer(string="Monthly installments", required=True, default=3)
    first_due = fields.Date(required=True)
    installment_ids = fields.One2many("coaching.installment", "plan_id", readonly=True, copy=False)
    received = fields.Monetary(compute="_balances")
    credits = fields.Monetary(compute="_balances")
    refunded = fields.Monetary(compute="_balances", string="Cash refunded")
    other = fields.Monetary(compute="_balances", string="Other reconciliations")
    unbilled = fields.Monetary(compute="_balances")
    outstanding = fields.Monetary(compute="_balances")
    overdue = fields.Monetary(compute="_balances")
    _one_plan = models.Constraint("UNIQUE(admission_id)", "This admission already has a fee plan.")
    _inputs = {"admission_id", "partner_id", "structure_id", "course_fee", "admission_fee", "discount",
               "count", "first_due", "discount_reason"}

    @api.onchange("admission_id")
    def _onchange_admission(self):
        if self.admission_id:
            self.partner_id = self.admission_id.student_id.partner_id
            self.course_fee = self.admission_id.agreed_fee
            self.admission_fee = 0

    @api.depends("course_fee", "admission_fee", "discount", "approved_by")
    def _totals(self):
        for plan in self:
            plan.gross = plan.course_fee + plan.admission_fee
            plan.net = plan.gross - (plan.discount if plan.approved_by else 0)

    @api.depends("net", "installment_ids.received", "installment_ids.credits", "installment_ids.refunded", "installment_ids.other",
                 "installment_ids.unbilled", "installment_ids.outstanding", "installment_ids.overdue")
    def _balances(self):
        for plan in self:
            lines = plan.installment_ids
            for key in ("received", "credits", "refunded", "other", "unbilled", "outstanding", "overdue"):
                plan[key] = sum(lines.mapped(key)) if lines else (plan.net if key in ("outstanding", "unbilled") else 0)

    def _validate_plan(self):
        for plan in self:
            admission = plan.sudo().admission_id
            if admission.state != "active" or not plan.partner_id.active:
                raise ValidationError(self.env._("Choose an active admission and payer."))
            if (plan.currency_id.compare_amounts(plan.gross, admission.agreed_fee)
                    or plan.discount >= plan.gross or min(plan.course_fee, plan.admission_fee, plan.discount) < 0):
                raise ValidationError(self.env._("Gross fees must match the agreed fee and the net must be positive."))
            if not 1 <= plan.count <= 120:
                raise ValidationError(self.env._("Choose between 1 and 120 monthly installments."))

    @api.model_create_multi
    def create(self, vals_list):
        self.browse().check_access("create")
        _serialize(self.env)
        for vals in vals_list:
            if vals.keys() - self._inputs:
                raise ValidationError(self.env._("Approval and installments are generated by the workflow."))
            _amounts(self.env, vals, ("course_fee", "admission_fee", "discount"))
        plans = super().create([dict(v, approved_by=False, approved_at=False) for v in vals_list])
        plans._validate_plan()
        return plans

    def write(self, vals):
        self.check_access("write")
        _serialize(self.env)
        if vals.keys() - (self._inputs - {"admission_id"}) or any(p.approved_by or p.installment_ids for p in self):
            raise ValidationError(self.env._("Approved or scheduled plans cannot be changed."))
        _amounts(self.env, vals, ("course_fee", "admission_fee", "discount"))
        result = super().write(vals)
        self._validate_plan()
        return result

    def action_approve(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("gt_coaching_centre.manager"):
            raise AccessError(self.env._("Only the Centre Manager can approve the plan and discount."))
        _serialize(self.env)
        self._validate_plan()
        if not self.approved_by:
            reason = (self.discount_reason or "").strip()
            if self.discount and not reason:
                raise ValidationError(self.env._("Enter a reason before approving a discount."))
            super().write({"approved_by": self.env.uid, "approved_at": fields.Datetime.now(),
                           "discount_reason": reason if self.discount else False})
            self.admission_id._event(self.env._("Fee plan approved. Discount %s", self.discount))
        return True

    def action_schedule(self):
        self.ensure_one()
        self.check_access("read")
        _accountant(self.env)
        _serialize(self.env)
        self._validate_plan()
        if not self.approved_by:
            raise ValidationError(self.env._("Ask the Centre Manager to approve the plan first."))
        if self.installment_ids:
            return True
        cur = self.currency_id
        share = cur.round(self.net / self.count)
        last = cur.round(self.net - share * (self.count - 1))
        if min(share, last) <= 0:
            raise ValidationError(self.env._("Reduce the number of installments for this amount."))
        self.env["coaching.installment"].sudo().with_context({}).create([
            {"plan_id": self.id, "number": i + 1, "amount": last if i == self.count - 1 else share,
             "due_date": self.first_due + relativedelta(months=i)}
            for i in range(self.count)
        ])
        return True


class Installment(models.Model):
    _name = "coaching.installment"
    _inherit = "coaching.report.export"
    _description = "Fee installment"
    _order = "due_date, id"
    _rec_name = "plan_id"

    plan_id = fields.Many2one("coaching.fee.plan", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="plan_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="plan_id.currency_id")
    student_name = fields.Char(related="plan_id.student_name")
    number = fields.Integer(required=True)
    due_date = fields.Date(required=True, index=True)
    amount = fields.Monetary(required=True)
    move_id = fields.Many2one("account.move", groups="gt_coaching_centre.finance", ondelete="restrict", readonly=True, copy=False)
    received = fields.Monetary(compute="_balances")
    credits = fields.Monetary(compute="_balances")
    refunded = fields.Monetary(compute="_balances", string="Cash refunded")
    other = fields.Monetary(compute="_balances", string="Other reconciliations")
    unbilled = fields.Monetary(compute="_balances")
    outstanding = fields.Monetary(compute="_balances", search="_search_outstanding")
    overdue = fields.Monetary(compute="_balances", search="_search_overdue")
    _number = models.Constraint("UNIQUE(plan_id,number)", "Duplicate installment.")
    _move = models.Constraint("UNIQUE(move_id)", "Invoice already linked.")

    @api.depends("amount", "due_date", "move_id.state", "move_id.amount_residual",
                 "move_id.line_ids.matched_credit_ids", "move_id.line_ids.matched_debit_ids",
                 "move_id.reversal_move_ids.state", "move_id.reversal_move_ids.amount_residual")
    @api.depends_context("tz")
    def _balances(self):
        for line in self:
            move = line.sudo().move_id
            posted = move.state == "posted"
            line.unbilled = 0 if posted else line.amount
            line.outstanding = move.amount_residual if posted else line.amount
            line.overdue = line.outstanding if line.due_date < fields.Date.context_today(line) else 0
            received = credits = refunded = 0
            if posted:
                partials, _ = move._get_reconciled_invoices_partials()
                for _, amount, counterpart in partials:
                    entry = counterpart.move_id
                    payment = entry.origin_payment_id
                    if entry.move_type == "out_refund":
                        credits += amount
                    elif payment and payment.payment_type == "inbound" and payment.state in ("paid", "reconciled"):
                        liquidity, partners, adjustments = payment._seek_for_lines()
                        if (payment.currency_id == line.currency_id and liquidity and counterpart in partners
                                and not adjustments and not entry.reversal_move_ids):
                            received += amount
                # A paid refund against a previously paid invoice is a separate
                # cash outflow. It does not reopen the original receivable.
                for credit in move.reversal_move_ids.filtered(
                    lambda m: m.state == "posted" and m.move_type == "out_refund" and m.currency_id == line.currency_id
                ):
                    for _, amount, counterpart in credit._get_reconciled_invoices_partials()[0]:
                        payment = counterpart.move_id.origin_payment_id
                        if (payment and payment.payment_type == "outbound"
                                and payment.state in ("paid", "reconciled") and payment.currency_id == line.currency_id
                                and not counterpart.move_id.reversal_move_ids):
                            liquidity, partners, adjustments = payment._seek_for_lines()
                            if liquidity and counterpart in partners and not adjustments:
                                refunded += amount
            line.refunded = refunded
            line.received = received
            line.credits = credits
            line.other = line.currency_id.round(line.amount - line.outstanding - received - credits)

    def _positive(self, field, operator, value):
        if operator != ">" or value != 0:
            return NotImplemented
        return [("id", "in", self.search([]).filtered(lambda line: line[field] > 0).ids)]

    def _search_outstanding(self, operator, value):
        return self._positive("outstanding", operator, value)

    def _search_overdue(self, operator, value):
        return self._positive("overdue", operator, value)

    def action_invoice(self):
        self.ensure_one()
        self.check_access("read")
        _accountant(self.env)
        _serialize(self.env)
        plan = self.plan_id
        if not self.move_id:
            plan._validate_plan()
            config = plan.structure_id
            config._validate_config()
            if not plan.approved_by or self.currency_id.compare_amounts(sum(plan.installment_ids.mapped("amount")), plan.net):
                raise ValidationError(self.env._("The installment total must equal the approved fee."))
            move = self.env["account.move"].with_company(self.company_id).with_context(
                {}, allowed_company_ids=self.company_id.ids, default_move_type="out_invoice"
            ).create({
                "move_type": "out_invoice", "company_id": self.company_id.id, "partner_id": plan.partner_id.id,
                "currency_id": self.currency_id.id, "invoice_date": fields.Date.context_today(self),
                "invoice_payment_term_id": False, "invoice_date_due": self.due_date,
                "invoice_origin": plan.name,
                "invoice_line_ids": [Command.create({
                    "product_id": config.product_id.id, "account_id": config.account_id.id,
                    "name": self.env._("%(plan)s · Installment %(n)s", plan=plan.name, n=self.number),
                    "quantity": 1, "price_unit": self.amount, "tax_ids": [Command.set(config.tax_id.ids)],
                })],
            })
            self.sudo().write({"move_id": move.id})
            self._verify_invoice()
        self.move_id.check_access("read")
        return {"type": "ir.actions.act_window", "res_model": "account.move",
                "res_id": self.move_id.id, "views": [(False, "form")]}

    def _verify_invoice(self):
        for part in self:
            move, plan = part.move_id, part.plan_id
            config = plan.structure_id
            items = move.invoice_line_ids.filtered(lambda l: l.display_type == "product")
            if (move.move_type != "out_invoice" or move.company_id != part.company_id
                    or move.currency_id != part.currency_id or move.partner_id != plan.partner_id
                    or move.invoice_date_due != part.due_date or move.invoice_payment_term_id
                    or len(items) != 1 or items.product_id != config.product_id or items.account_id != config.account_id
                    or items.tax_ids != config.tax_id or items.quantity != 1 or items.discount
                    or part.currency_id.compare_amounts(move.amount_total, part.amount)):
                raise ValidationError(self.env._("Invoice details must match the approved installment."))


class Move(models.Model):
    _inherit = "account.move"

    def _fee_parts(self):
        parts = self.env["coaching.installment"].sudo()
        return parts.search([("move_id", "in", self.ids)]) if self else parts

    def _post(self, soft=True):
        parts = self._fee_parts()
        if parts:
            _accountant(self.env)
            parts.with_env(self.env).check_access("read")
            _serialize(self.env)
            parts.plan_id._validate_plan()
            parts._verify_invoice()
        posted = super()._post(soft=soft)
        parts._verify_invoice()
        return posted

    def write(self, vals):
        protected = {"partner_id", "company_id", "currency_id", "move_type", "invoice_payment_term_id",
                     "invoice_date_due", "invoice_date", "invoice_line_ids", "line_ids"}
        if vals.keys() & (protected | {"state", "posted_before"}):
            for part in self._fee_parts():
                if "company_id" in vals and vals["company_id"] != part.company_id.id:
                    raise ValidationError(self.env._("The invoice must remain in the installment company."))
                if vals.get("state") == "posted":
                    _accountant(self.env)
                    part._verify_invoice()
                if part.move_id.posted_before and (vals.keys() & protected or vals.get("state") in ("draft", "cancel")
                                                   or vals.get("posted_before") is False):
                    raise ValidationError(self.env._("Use a native credit note to correct a posted fee invoice."))
        return super().write(vals)


class FeeMoveLine(models.Model):
    _inherit = "account.move.line"

    def write(self, vals):
        monetary = {"price_unit", "quantity", "discount", "tax_ids", "partner_id", "account_id",
                    "product_id", "balance", "debit", "credit", "currency_id", "amount_currency", "date_maturity"}
        if monetary.intersection(vals) and self.sudo().move_id.filtered("posted_before")._fee_parts():
            raise ValidationError(self.env._("Use a credit note to adjust posted fee lines."))
        return super().write(vals)


class StatementReport(models.AbstractModel):
    _name = "report.gt_coaching_centre.fee_statement"
    _description = "Coaching fee statement"

    def _get_report_values(self, docids, data=None):
        docs = self.env["coaching.fee.plan"].browse(docids)
        docs.check_access("read")
        return {"docs": docs, "doc_model": docs._name, "doc_ids": docs.ids, "printed": fields.Date.context_today(docs)}


class OpenFeeReport(models.AbstractModel):
    _name = "report.gt_coaching_centre.open_fees"
    _description = "Coaching outstanding fees"

    def _get_report_values(self, docids, data=None):
        docs = self.env["coaching.installment"].browse(docids)
        docs.check_access("read")
        return {"docs": docs, "doc_model": docs._name, "doc_ids": docs.ids, "printed": fields.Date.context_today(docs)}
