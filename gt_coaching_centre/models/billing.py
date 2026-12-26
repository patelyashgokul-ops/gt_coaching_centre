# Copyright 2026 Golok Technology. See LICENSE.
import logging
from math import isfinite

from odoo import api, fields, models, Command
from odoo.exceptions import AccessError, UserError
from .centre import C, M, F, form, link, require, staff, today, lock


_logger = logging.getLogger(__name__)


def finance(env):
    if not (env.user.has_group(F) and env.user.has_group('account.group_account_invoice')):
        raise AccessError('Assign Coaching Finance and standard Invoicing rights.')


class Accounts(models.Model):
    _inherit = 'gt.coaching.enrollment'
    billing_ids = fields.One2many('gt.coaching.billing', 'enrollment_id', groups=F)

    def action_billing(self):
        self.ensure_one()
        finance(self.env)
        self.check_access('read')
        if self.billing_ids:
            return form(self.billing_ids)
        return dict(type='ir.actions.act_window', res_model='gt.coaching.billing', views=[(False, 'form')],
                    context=dict(default_company_id=self.company_id.id, default_enrollment_id=self.id))


class Billing(models.Model):
    _name = 'gt.coaching.billing'
    _inherit = 'gt.coaching.task'
    _description = 'Installment review'
    _rec_name = 'enrollment_id'
    _roles = 'finance'
    _inputs = 'enrollment_id owner_id payer_id product_id price invoice_date term_id'
    _changes = 'owner_id payer_id product_id price invoice_date term_id'

    enrollment_id = link('enrollment', required=True)
    owner_id = M('res.users', required=True, check_company=True, default=lambda s: s.env.user)
    payer_id = M('res.partner', required=True, check_company=True, ondelete='restrict')
    product_id = M('product.product', required=True, check_company=True, ondelete='restrict')
    price = fields.Monetary(required=True)
    currency_id = M(related='company_id.currency_id')
    invoice_date = fields.Date(required=True, default=fields.Date.today)
    term_id = M('account.payment.term', check_company=True, required=True, ondelete='restrict')
    move_id = M('account.move', check_company=True, ondelete='restrict', copy=False)
    expected = fields.Monetary(copy=False)
    total = fields.Monetary(related='move_id.amount_total', compute_sudo=False)
    status = C(compute='_balances')
    overdue = fields.Monetary(compute='_balances', search='_search_overdue')
    due_today = fields.Monetary(compute='_balances')
    future = fields.Monetary(compute='_balances')
    received = fields.Monetary(compute='_balances')
    other = fields.Monetary(compute='_balances')
    outstanding = fields.Monetary(compute='_balances')
    review = fields.Boolean(compute='_balances')
    _one = models.Constraint('UNIQUE(enrollment_id)', 'Open the existing billing record.')
    _move = models.Constraint('UNIQUE(move_id)', 'Invoice already linked.')

    def _validate(self):
        finance(self.env)
        for r in self:
            staff(r.owner_id, r.company_id, 'finance')
            require(r.owner_id.sudo().has_group('account.group_account_invoice'), 'The owner needs Invoicing access.')
            require(r.enrollment_id.state == 'active' and r.product_id.type == 'service'
                    and r.product_id.active and r.product_id.sale_ok and r.payer_id.active
                    and isfinite(r.price) and r.currency_id.compare_amounts(r.price, 0) > 0
                    and r.term_id.active and r.term_id.line_ids and not r.term_id.early_discount
                    and all(l.value_amount > 0 and l.nb_days >= 0 for l in r.term_id.line_ids),
                    'Check active enrollment, payer, saleable service, positive fee and ordinary positive terms without discounts.')

    def write(self, vals):
        self._guard()
        if set(vals) == {'owner_id'}:
            finance(self.env)
            require(len(self.company_id) <= 1, 'Reassign one company at a time.')
            owner = self.env['res.users'].browse(vals['owner_id'])
            for row in self:
                staff(owner, row.company_id, 'finance')
                require(owner.sudo().has_group('account.group_account_invoice'), 'Select an invoicing owner.')
            self._update_fields(vals)
            self.action_review()
            return True
        require(all(not r.move_id or r.move_id.state == 'draft' and not r.move_id.posted_before for r in self),
                'Review posted or cancelled invoices in Accounting.')
        return super().write(vals)

    def _values(self):
        return dict(move_type='out_invoice', company_id=self.company_id.id, partner_id=self.payer_id.id,
                    invoice_date=self.invoice_date, invoice_payment_term_id=self.term_id.id,
                    currency_id=self.currency_id.id, invoice_line_ids=[Command.create(dict(
                        product_id=self.product_id.id, quantity=1, price_unit=self.price))])

    def action_prepare_invoice(self):
        self.ensure_one()
        finance(self.env)
        self._guard()
        if self.move_id:
            return form(self.move_id)
        self.check_access('write')
        self._validate()
        with self.env.cr.savepoint():
            move = self._clean().env['account.move'].with_company(self.company_id).create(self._values())
            self._update_fields(dict(move_id=move.id, expected=move.amount_total))
            self._verify()
        return form(self.move_id)

    def action_refresh(self):
        self.ensure_one()
        self._guard()
        self._validate()
        m = self.move_id
        require(m.state == 'draft' and not m.posted_before, 'Only an original draft can be rebuilt.')
        vals = self._values()
        vals['invoice_line_ids'].insert(0, Command.clear())
        m._clean_coaching_context().write(vals)
        self._update_fields({'expected': m.amount_total})
        self._verify()
        return form(m)

    def _verify(self):
        self._validate()
        m = self.move_id
        lines = m.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
        terms = m.line_ids.filtered(lambda l: l.display_type == 'payment_term')
        require(m.move_type == 'out_invoice' and m.company_id == self.company_id and m.partner_id == self.payer_id
                and m.currency_id == self.currency_id and m.invoice_payment_term_id == self.term_id
                and m.invoice_date == self.invoice_date and len(lines) == 1 and lines.product_id == self.product_id
                and lines.quantity == 1 and not lines.discount and lines.price_unit == self.price
                and m.amount_total > 0 and self.currency_id.compare_amounts(m.amount_total, self.expected) == 0
                and terms and all(l.date_maturity and l.balance > 0 for l in terms),
                'Invoice differs from agreed terms. Correct the billing record and rebuild the original draft.')

    @api.depends('move_id.state', 'move_id.amount_residual', 'move_id.payment_state',
                 'move_id.line_ids.amount_residual', 'move_id.line_ids.matched_credit_ids')
    def _balances(self):
        finance(self.env)
        for r in self:
            m, cur = r.move_id, r.currency_id
            r.status = m and (m.payment_state if m.state == 'posted' else m.state) or 'Unbilled'
            r.review = not m or m.state == 'cancel' or m.payment_state == 'reversed'
            r.overdue = r.due_today = r.future = r.received = r.other = r.outstanding = 0
            if m.state != 'posted':
                continue
            business = today(r.company_id)
            r.outstanding = m.amount_residual
            for l in m.line_ids.filtered(lambda line: line.account_type == 'asset_receivable'):
                if not l.date_maturity or l.amount_residual < 0 or l.balance <= 0:
                    r.review = True
                    continue
                key = 'overdue' if l.date_maturity < business else 'future' if l.date_maturity > business else 'due_today'
                r[key] += l.amount_residual
            if cur.compare_amounts(r.overdue + r.due_today + r.future, m.amount_residual):
                r.review = True
            partials, exchanges = m._get_reconciled_invoices_partials()
            if m.amount_total <= 0 or m.currency_id != cur or m.amount_residual < 0:
                r.review = True
            if exchanges:
                r.review = True
            for _partial, amount, line in partials:
                pay = line.move_id.origin_payment_id
                if pay:
                    liquidity, counterpart, writeoff = pay._seek_for_lines()
                    if (pay.payment_type == 'inbound' and pay.currency_id == cur and line in counterpart
                            and pay.state in ('paid', 'reconciled') and not writeoff and liquidity
                            and not line.move_id.reversal_move_ids):
                        r.received += amount
                    else:
                        r.review = True
                elif line.move_id.move_type == 'out_refund':
                    r.other += amount
                else:
                    r.review = True
            if cur.compare_amounts(m.amount_total - m.amount_residual, r.received + r.other):
                r.review = True

    def _search_overdue(self, operator, value):
        if operator != '>' or value != 0:
            return NotImplemented
        return [('id', 'in', self.search([('move_id.state', '=', 'posted')]).filtered(lambda r: r.overdue > 0).ids)]

    def action_review(self):
        finance(self.env)
        self._guard()
        for r in self:
            staff(r.owner_id, r.company_id, 'finance')
            require(r.owner_id.sudo().has_group('account.group_account_invoice'), 'Assign an invoicing owner.')
            r._task(r.owner_id if r.overdue > 0 else None)

    @api.model
    def _cron_review(self):
        # Process each owner's records with their real accounting and company access.
        lock(self.env)
        param = self.env['ir.config_parameter'].sudo()
        key = 'gt_coaching_centre.review_cursor'
        rows = self.sudo().search([('id', '>', param.get_int(key, 0))], order='id', limit=100)
        for r in rows:
            try:
                with self.env.cr.savepoint():
                    r.with_user(r.owner_id).with_context(allowed_company_ids=[r.company_id.id]).action_review()
            except UserError:
                # Keep the queue moving. The next sweep retries every skipped case.
                _logger.warning('Coaching reminder skipped for billing ID %s. Check owner and invoice access.', r.id)
        param.set_int(key, rows[-1].id if len(rows) == 100 else 0)


class Move(models.Model):
    _inherit = 'account.move'

    def _clean_coaching_context(self):
        return self.with_context({}, allowed_company_ids=self.env.companies.ids)

    def _coaching_bills(self):
        return self.env['gt.coaching.billing'].sudo().search([('move_id', 'in', self.ids)]) if self else self.env['gt.coaching.billing']

    def _post(self, soft=True):
        bills = self._coaching_bills()
        if bills:
            finance(self.env)
            lock(self.env)
            bills = bills.with_env(self.env)
            bills.check_access('read')
            for bill in bills:
                bill._verify()
        return super()._post(soft=soft)

    def write(self, vals):
        protected = {'partner_id', 'company_id', 'currency_id', 'move_type', 'invoice_payment_term_id',
                     'invoice_date', 'invoice_line_ids'}
        if protected.intersection(vals) or 'state' in vals or 'posted_before' in vals:
            for bill in self._coaching_bills():
                finance(self.env)
                if vals.get('state') == 'posted':
                    lock(self.env)
                    bill.with_env(self.env)._verify()
                if bill.move_id.posted_before:
                    require(not protected.intersection(vals) and vals.get('state') != 'draft' and vals.get('posted_before', True),
                            'Keep the original invoice. Use a native credit note for corrections.')
        return super().write(vals)
