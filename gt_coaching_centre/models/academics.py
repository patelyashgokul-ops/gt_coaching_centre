# Copyright 2026 Golok Technology. See LICENSE.
from math import isfinite

from odoo import fields, models
from odoo.exceptions import AccessError
from .centre import C, D, M, G, choice, link, require


class Mark(models.AbstractModel):
    _name = 'gt.coaching.mark'
    _inherit = 'gt.coaching.record'
    _description = 'Historical register entry'
    _rec_name = 'name'
    _roles = 'manager faculty'

    name = C(required=True, string='Student')
    enrollment_id = link('enrollment', required=True, groups=G)
    membership_id = link('membership', required=True, groups=G)

    def write(self, vals):
        self._guard()
        for row in self:
            row.session_id._teacher()
            require(not row._final(), 'Use a manager correction for finalized entries.')
        result = super().write(vals)
        self.sudo().enrollment_id.invalidate_recordset(['progress'])
        return result

    def action_correct(self, state, reason, score=None):
        self.ensure_one()
        self._guard('manager')
        require(self._final() and isinstance(reason, str) and reason.strip() and state != 'unmarked',
                'Enter a reason and final value for a finalized entry.')
        result = self._name == 'gt.coaching.result'
        require(state in (('scored', 'absent') if result else ('present','absent')), 'Select a valid final status.')
        vals = {'state': state}
        if result:
            require((state == 'scored') == (score is not None), 'Provide a score only for scored attempts.')
            vals['score'] = score or 0
        else:
            require(score is None, 'Attendance has no score.')
        old = self._value()
        with self.env.cr.savepoint():
            self._update_fields(vals)
            self._validate()
            self.enrollment_id.invalidate_recordset(['progress'])
            require(old != self._value(), 'Enter a changed value.')
            self.env['gt.coaching.correction'].sudo()._insert({
                'result_id' if result else 'attendance_id': self.id, 'company_id': self.company_id.id,
                'actor_id': self.env.uid, 'changed_at': D.now(), 'reason': reason, 'old': old, 'new': self._value()})

    def _value(self):
        return str(self.score) + ' scored' if self.state == 'scored' else self.state


class Attendance(models.Model):
    _name = 'gt.coaching.attendance'
    _inherit = 'gt.coaching.mark'
    _description = 'Attendance'
    _changes = 'state'
    session_id = link('session', required=True, index=True)
    state = choice('unmarked present absent')
    _unique = models.Constraint('UNIQUE(session_id,enrollment_id)', 'Already on this register.')

    def _final(self):
        return self.session_id.state == 'completed'


class Test(models.Model):
    _name = 'gt.coaching.test'
    _inherit = 'gt.coaching.record'
    _description = 'Assessment'
    _inputs = 'session_id name maximum'
    _changes = 'name maximum'
    _roles = 'manager faculty'
    session_id = link('session', required=True)
    name = C(required=True)
    maximum = fields.Float(required=True)
    state = choice('draft published')
    result_ids = fields.One2many('gt.coaching.result', 'test_id')

    def _validate(self):
        for r in self:
            r.session_id._teacher()
            require(isfinite(r.maximum) and r.maximum > 0, 'Maximum points must be finite and positive.')
            r.result_ids._validate()

    def write(self, vals):
        self._guard()
        require(all(t.state == 'draft' for t in self), 'Published tests are locked.')
        result = super().write(vals)
        self.sudo().enrollment_id.invalidate_recordset(['progress'])
        return result

    def action_register(self):
        self.ensure_one()
        self.session_id._teacher()
        self.check_access('read')
        require(self.state == 'draft', 'Already published.')
        self.session_id._populate(self.result_ids, 'test_id', self)

    def action_publish(self):
        self.ensure_one()
        self.session_id._teacher()
        self.check_access('read')
        require(self.state == 'draft' and self.session_id.state == 'completed' and self.result_ids,
                'Complete the class and enter results before publishing.')
        self.session_id._complete(self.result_ids)
        self._validate()
        self._update_fields({'state': 'published'})
        self.result_ids.sudo().enrollment_id.invalidate_recordset(['progress'])


class Result(models.Model):
    _name = 'gt.coaching.result'
    _inherit = 'gt.coaching.mark'
    _description = 'Result'
    _changes = 'state score'
    test_id = link('test', required=True, index=True)
    session_id = M(related='test_id.session_id', store=True)
    state = choice('unmarked scored absent')
    score = fields.Float()
    _unique = models.Constraint('UNIQUE(test_id,enrollment_id)', 'Already on this test.')

    def _final(self):
        return self.test_id.state == 'published'

    def _validate(self):
        for r in self:
            require(isfinite(r.score) and 0 <= r.score <= r.test_id.maximum and
                    (r.state == 'scored' or not r.score),
                    'Use a finite score within the test range. Clear points for absent or unmarked students.')


class Correction(models.Model):
    _name = 'gt.coaching.correction'
    _inherit = 'gt.coaching.record'
    _description = 'Correction log'
    _rec_name = 'reason'
    attendance_id = link('attendance')
    result_id = link('result')
    actor_id = M('res.users', required=True)
    changed_at = D(required=True)
    reason = C(required=True)
    old = C(required=True)
    new = C(required=True)
    _target = models.Constraint('CHECK(num_nonnulls(attendance_id,result_id)=1)', 'Select one entry.')


class Progress(models.Model):
    _inherit = 'gt.coaching.enrollment'

    progress = fields.Text(compute='_progress', groups=G)

    def _progress(self):
        def percent(n, d):
            return f'{n:g}/{d:g} ({100*n/d:.2f}%)' if d else 'No data'

        for r in self:
            domain = [('enrollment_id', '=', r.id)]
            att = self.env['gt.coaching.attendance'].search(domain + [('session_id.state', '=', 'completed')])
            results = self.env['gt.coaching.result'].search(domain + [('test_id.state', '=', 'published')])
            def summary(a, m):
                scored = m.filtered(lambda x: x.state == 'scored')
                return ('Attendance ' + percent(len(a.filtered(lambda x: x.state == 'present')), len(a))
                        + '    Marks ' + percent(sum(scored.mapped('score')), sum(scored.mapped('test_id.maximum'))))
            lines = [summary(att, results)]
            for b in r.period_ids.batch_id:
                a = att.filtered(lambda x: x.session_id.batch_id == b)
                m = results.filtered(lambda x: x.session_id.batch_id == b)
                lines.extend(['', b.name + ' · ' + summary(a, m)])
                for row in a.sorted(lambda x: x.session_id.starts_at):
                    s = row.session_id
                    lines.append(f'{s.starts_at} UTC   {s.name}   {row.state}')
                    for mark in m.filtered(lambda x: x.session_id == s):
                        value = 'Absent' if mark.state == 'absent' else f'{mark.score:g}/{mark.test_id.maximum:g}'
                        lines.append(f'    {mark.test_id.name}    {value}')
            r.progress = '\n'.join(lines)

    def action_progress(self):
        self._authorize_report()
        return self.env.ref('gt_coaching_centre.print_progress').report_action(self)

    def _authorize_report(self):
        if not self.env.user.has_group(G) or not self or self.exists() != self:
            raise AccessError('Select accessible enrollments as a coaching manager.')
        self.check_access('read')


class ProgressReport(models.AbstractModel):
    _name = 'report.gt_coaching_centre.progress'
    _description = 'Combined progress'

    def _get_report_values(self, docids, data=None):
        rows = self.env['gt.coaching.enrollment'].browse(docids)
        rows._authorize_report()
        return dict(docs=rows, doc_ids=rows.ids, doc_model=rows._name)
