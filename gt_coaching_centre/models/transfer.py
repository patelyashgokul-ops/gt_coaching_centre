# Copyright 2026 Golok Technology. See LICENSE.
from odoo import api, fields, models
from .centre import C, D, M, choice, form, link, require, staff


class Transfer(models.Model):
    _name = 'gt.coaching.transfer'
    _inherit = 'gt.coaching.task'
    _description = 'Transfer decision'
    _rec_name = 'enrollment_id'
    _order = 'id desc'
    enrollment_id = link('enrollment', required=True)
    source_id = link('membership', required=True)
    source_batch_id = M(related='source_id.batch_id', store=True)
    target_id = link('batch', required=True)
    reason = C(required=True)
    requester_id = M('res.users', required=True)
    requested = D(required=True)
    state = choice('pending approved rejected')
    actor_id = M('res.users')
    decided = D()
    rejection = C()
    outcome_id = link('membership')
    _pending = models.UniqueIndex("(enrollment_id) WHERE state='pending'", 'Resolve the pending request first.')

    def action_approve(self):
        self.ensure_one()
        self._guard()
        if self.state == 'approved':
            return form(self)
        e = self.enrollment_id
        e.check_access('read')
        require(self.state == 'pending' and self.source_id == e._period() and self.target_id != e.batch_id,
                'The source has changed or the request is closed. Review the timeline.')
        self.target_id._eligible(e.course_id)
        now = D.now()
        with self.env.cr.savepoint():
            e._cut(now, self.target_id)
            p = e._open(self.target_id, now)
            self._decide('approved', now, outcome_id=p.id)
        return form(self)

    def action_reject(self, reason):
        self.ensure_one()
        self._guard()
        require(self.state == 'pending' and isinstance(reason, str) and reason.strip(), 'Enter a rejection reason.')
        self._decide('rejected', D.now(), rejection=reason)

    def _decide(self, state, now, **values):
        self.sudo()._update_fields(dict(values, state=state, decided=now, actor_id=self.env.uid))
        self._task()
        if (self.requester_id.active and self.company_id in self.requester_id.sudo().company_ids
                and self.with_user(self.requester_id).with_context(allowed_company_ids=[self.company_id.id]).has_access('read')):
            self._task(self.requester_id)


class Request(models.Model):
    _inherit = 'gt.coaching.enrollment'

    def action_request_transfer(self, target_id, reason):
        self.ensure_one()
        self._guard('manager counselor')
        p = self._period()
        target = self.env['gt.coaching.batch'].browse(int(target_id))
        require(p and self.state == 'active' and target != p.batch_id and isinstance(reason, str) and reason.strip(),
                'Choose a different batch and give a reason for this active enrollment.')
        target._eligible(self.course_id)
        model = self.env['gt.coaching.transfer']
        require(not model.search_count([('enrollment_id', '=', self.id), ('state', '=', 'pending')]),
                'Resolve the pending request first.')
        manager = p.batch_id.manager_id
        staff(manager, self.company_id, 'manager')
        row = model.sudo()._insert(dict(company_id=self.company_id.id, enrollment_id=self.id, source_id=p.id,
            target_id=target.id, reason=reason, requester_id=self.env.uid, requested=D.now()))
        row._task(manager)
        return form(row.with_env(self.env))


class Workflow(models.TransientModel):
    _name = 'gt.coaching.wizard'
    _description = 'Coaching action'
    _check_company_auto = True
    company_id = M('res.company', required=True, default=lambda s: s.env.company)
    demo_id = link('demo')
    enrollment_id = link('enrollment')
    transfer_id = link('transfer')
    attendance_id = link('attendance')
    result_id = link('result')
    batch_id = link('batch')
    reason = C()
    status = choice('present absent scored')
    score = fields.Float()
    preview = fields.Text(compute='_preview')

    @api.depends('batch_id', 'enrollment_id')
    def _preview(self):
        for w in self:
            lines = ['Same course and terms only. All history stays with this enrollment.']
            for b in w.enrollment_id.batch_id | w.batch_id:
                lines.append(f'{b.name} · {b.available} free · {b.faculty_id.name}')
                for s in self.env['gt.coaching.session'].search([
                        ('batch_id', '=', b.id), ('state', '=', 'planned')], order='starts_at', limit=5):
                    lines.append(f'{s.starts_at} – {s.ends_at} UTC')
            w.preview = '\n'.join(lines)

    def action_apply(self):
        self.ensure_one()
        self.check_access('read')
        self._check_company()
        if self.attendance_id:
            require(self.status in ('present', 'absent'), 'Select Present or Absent for attendance.')
        if self.result_id:
            require(self.status in ('scored', 'absent'), 'Select Scored or Absent for a result.')
        require(sum(bool(r) for r in (self.demo_id, self.enrollment_id, self.transfer_id,
                self.attendance_id, self.result_id)) == 1, 'Select one action.')
        if self.demo_id:
            return self.demo_id.action_enroll(self.batch_id.id)
        if self.enrollment_id:
            return self.enrollment_id.action_request_transfer(self.batch_id.id, self.reason)
        if self.transfer_id:
            self.transfer_id.action_reject(self.reason)
        elif self.attendance_id:
            self.attendance_id.action_correct(self.status, self.reason)
        else:
            self.result_id.action_correct(self.status, self.reason, self.score if self.status == 'scored' else None)
        return {'type': 'ir.actions.act_window_close'}
