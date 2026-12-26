# Copyright 2026 Golok Technology. See LICENSE.
from odoo import api, fields, models
from odoo.tools import SQL
from odoo.exceptions import AccessError
from .centre import D, F, G, OPS, PREFIX
from .billing import finance


class Work(models.Model):
    _name = 'gt.coaching.work'
    _description = 'My work by company'
    _auto = False
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', readonly=True)
    callbacks = fields.Integer(compute='_counts', groups=OPS)
    demos = fields.Integer(compute='_counts', groups=OPS)
    classes = fields.Integer(compute='_counts', groups=PREFIX + 'faculty')
    registers = fields.Integer(compute='_counts', groups=PREFIX + 'faculty')
    seats = fields.Integer(compute='_counts', groups=G)
    decisions = fields.Integer(compute='_counts', groups=G)
    unbilled = fields.Integer(compute='_counts', groups=F)
    overdue = fields.Integer(compute='_counts', groups=F)

    @property
    def _table_sql(self):
        return SQL('(SELECT id, id AS company_id FROM res_company)')

    def _queue(self, key):
        queues = {
            'callbacks': ('inquiry', [('owner_id', '=', self.env.uid), ('state', 'in', ['new','booked','attended'])]),
            'demos': ('demo', [('state', '=', 'booked')]),
            'classes': ('session', [('faculty_id', '=', self.env.uid), ('state', '=', 'planned')]),
            'registers': ('session', [('faculty_id', '=', self.env.uid), ('state', '=', 'planned'), ('starts_at', '<=', D.now())]),
            'seats': ('batch', [('state', '=', 'running')]),
            'decisions': ('transfer', [('state', '=', 'pending')]),
            'unbilled': ('enrollment', [('state', '=', 'active'), ('billing_ids', 'not any', [('move_id', '!=', False)])]),
            'overdue': ('billing', [('overdue', '>', 0)]),
        }
        if key not in queues or not self.has_field_access(self._fields[key], 'read'):
            raise AccessError('Select a queue for your role.')
        if key in ('overdue', 'unbilled'):
            finance(self.env)
        model, domain = queues[key]
        rows = self.env['gt.coaching.' + model].search([('company_id', '=', self.company_id.id)] + domain)
        if key == 'registers':
            rows = rows.filtered('missing')
        return rows

    @api.depends_context('uid', 'company')
    def _counts(self):
        for row in self:
            for key in ('callbacks','demos','classes','registers','seats','decisions','unbilled','overdue'):
                if not row.has_field_access(row._fields[key], 'read'):
                    continue
                if key in ('overdue','unbilled') and not self.env.user.has_group('account.group_account_invoice'):
                    row[key] = 0
                    continue
                items = row._queue(key)
                row[key] = sum(items.mapped('available')) if key == 'seats' else len(items)

    def action_open(self):
        self.ensure_one()
        self.check_access('read')
        key = self.env.context.get('queue')
        items = self._queue(key)
        return dict(type='ir.actions.act_window', name=self._fields[key].string, res_model=items._name,
                    views=[(False,'list'),(False,'form')], domain=[('id','in',items.ids)],
                    context=dict(default_company_id=self.company_id.id))
