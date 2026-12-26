# Copyright 2026 Golok Technology. See LICENSE.
import re
from datetime import timezone
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.exceptions import AccessError
from .centre import C, D, M, G, OPS, choice, form, link, require, staff, today


class Task(models.AbstractModel):
    _name = 'gt.coaching.task'
    _inherit = ['gt.coaching.record', 'mail.thread', 'mail.activity.mixin']
    _description = 'Staff work item'
    task_id = M('mail.activity', copy=False, groups='base.group_system')


class Inquiry(models.Model):
    _name = 'gt.coaching.inquiry'
    _inherit = 'gt.coaching.task'
    _description = 'Inquiry'
    _roles = 'manager counselor'
    _inputs = 'owner_id name contact source course_id student_id follow_up lost_reason'
    _changes = _inputs

    owner_id = M('res.users', required=True, default=lambda s: s.env.user, check_company=True)
    name = C(required=True)
    contact = C(required=True)
    normalized = C(compute='_normalize', store=True, index=True)
    duplicate = fields.Boolean(compute='_duplicates')
    source = C(required=True)
    course_id = link('course', required=True)
    student_id = M('res.partner', check_company=True)
    follow_up = fields.Date(required=True, default=fields.Date.today)
    lost_reason = C()
    state = choice('new booked attended enrolled lost')
    demo_ids = fields.One2many('gt.coaching.demo', 'inquiry_id', readonly=True)

    @api.depends('contact')
    def _normalize(self):
        for r in self:
            r.normalized = re.sub(r'[\s()+.-]', '', r.contact or '').casefold()

    @api.depends('normalized', 'company_id')
    def _duplicates(self):
        for r in self:
            r.duplicate = bool(r.normalized and self.search_count([
                ('id', '!=', r._origin.id or 0), ('normalized', '=', r.normalized),
                ('company_id', '=', r.company_id.id)]))

    def _validate(self):
        for r in self:
            staff(r.owner_id, r.company_id, self._roles)
            require(r.normalized and r.course_id.active and r.course_id.state == 'running',
                    'Enter contact details and choose a running course.')
            r._task(r.owner_id, r.follow_up)

    def write(self, vals):
        self._guard()
        for r in self:
            require(r.state not in ('enrolled', 'lost'), 'This inquiry is closed.')
            require('course_id' not in vals or not r.demo_ids, 'Keep the original demo course.')
        return super().write(vals)

    def action_lost(self):
        self.ensure_one()
        self._guard()
        require(self.state in ('new', 'attended') and (self.lost_reason or '').strip(),
                'Cancel pending bookings and enter a reason first.')
        self._update_fields({'state': 'lost'})
        self._task()


class Session(models.Model):
    _name = 'gt.coaching.session'
    _inherit = 'gt.coaching.record'
    _description = 'Class'
    _inputs = 'name batch_id starts_at ends_at'
    _changes = _inputs
    _order = 'starts_at desc'

    name = C(required=True)
    batch_id = link('batch', required=True)
    faculty_id = M(related='batch_id.faculty_id', store=True, index=True)
    starts_at = D(required=True, index=True)
    ends_at = D(required=True)
    state = choice('planned completed cancelled')
    attendance_ids = fields.One2many('gt.coaching.attendance', 'session_id')
    missing = fields.Integer(compute='_missing')

    def _missing(self):
        for r in self:
            r.missing = len(r._roster()) - len(r.attendance_ids.filtered(
                lambda a: a.state != 'unmarked')) if r.id and r.state == 'planned' else 0

    def _validate(self):
        for r in self:
            b = r.batch_id
            tz = ZoneInfo(b.tz)
            def local(t):
                return t.replace(tzinfo=timezone.utc).astimezone(tz).date()
            require(b.active and b.state == 'running' and D.now() < r.starts_at < r.ends_at
                    and b.start_date <= local(r.starts_at) <= local(r.ends_at) <= b.end_date,
                    'Schedule a future class with positive duration inside running batch dates.')
            staff(b.faculty_id, b.company_id, 'faculty')
            require(not self.sudo().search_count([
                ('id', '!=', r.id), ('state', '!=', 'cancelled'),
                ('starts_at', '<', r.ends_at), ('ends_at', '>', r.starts_at),
                '|', ('batch_id', '=', b.id), ('faculty_id', '=', b.faculty_id.id)]),
                'This batch or teacher already has a class during this time.')

    def write(self, vals):
        self._guard()
        for r in self:
            require(r.state == 'planned' and r.starts_at > D.now() and not r._dependent(),
                    'Only future classes without bookings or academic records may change.')
        return super().write(vals)

    def _dependent(self):
        return any(self.env['gt.coaching.' + m].sudo().search_count([('session_id', '=', self.id)])
                   for m in ('demo', 'attendance', 'test'))

    def action_cancel(self):
        self.ensure_one()
        self._guard()
        require(self.state == 'planned' and self.starts_at > D.now() and not self.attendance_ids
                and not self.env['gt.coaching.test'].search_count([('session_id', '=', self.id)]),
                'Only future classes without academic records may be cancelled.')
        for d in self.env['gt.coaching.demo'].search([('session_id', '=', self.id), ('state', '=', 'booked')]):
            d.action_cancel()
        self._update_fields({'state': 'cancelled'})

    def _roster(self):
        periods = self.env['gt.coaching.membership'].sudo()
        if self.state == 'cancelled':
            return periods
        return periods.search([('batch_id', '=', self.batch_id.id), ('company_id', '=', self.company_id.id),
                               ('start', '<=', self.starts_at), '|', ('end', '=', False),
                               ('end', '>', self.starts_at)])

    def _teacher(self):
        self.ensure_one()
        self._guard('manager faculty')
        if self.faculty_id != self.env.user and not self.env.user.has_group(G):
            raise AccessError('Only the assigned teacher or manager may enter marks.')
        require(self.state != 'cancelled' and self.starts_at <= D.now(), 'Wait for the class to begin.')

    def action_register(self):
        self._teacher()
        require(self.state == 'planned', 'Attendance is finalized.')
        self._populate(self.attendance_ids, 'session_id', self)

    def _populate(self, rows, key, parent):
        for p in self._roster() - rows.sudo().membership_id:
            rows.sudo()._insert({key: parent.id, 'membership_id': p.id, 'enrollment_id': p.enrollment_id.id,
                                 'company_id': self.company_id.id, 'name': p.enrollment_id.student_id.name})
        parent.invalidate_recordset()

    def _complete(self, rows):
        require(self.ends_at <= D.now() and self._roster() == rows.sudo().membership_id
                and all(r.state != 'unmarked' for r in rows), 'Wait for class end and mark every student.')

    def action_complete(self):
        self._teacher()
        require(self.state == 'planned', 'Already completed.')
        self._complete(self.attendance_ids)
        self._update_fields({'state': 'completed'})
        self.attendance_ids.sudo().enrollment_id.invalidate_recordset(['progress'])


class Demo(models.Model):
    _name = 'gt.coaching.demo'
    _inherit = 'gt.coaching.record'
    _description = 'Guest demo'
    _rec_name = 'inquiry_id'
    _roles = 'manager counselor'
    _inputs = 'inquiry_id session_id'
    inquiry_id = link('inquiry', required=True)
    session_id = link('session', required=True)
    state = choice('booked attended no_show cancelled')
    _booking = models.UniqueIndex("(inquiry_id) WHERE state='booked'", 'Cancel the previous booking first.')

    def _validate(self):
        for d in self:
            i, s = d.inquiry_id, d.session_id
            require(i.state == 'new' and s.state == 'planned' and s.starts_at > D.now()
                    and s.batch_id.course_id == i.course_id, 'Choose a future class for this inquiry’s course.')
            i._update_fields({'state': 'booked'})

    def _resolve(self, state):
        self.ensure_one()
        self._guard()
        require(self.state == 'booked' and (state == 'cancelled' or self.session_id.state == 'completed'),
                'Choose a pending demo. Attendance requires a completed class.')
        self._update_fields({'state': state})
        self.flush_recordset(['state'])
        self.inquiry_id._update_fields({'state': 'attended' if state == 'attended' else 'new'})

    def action_cancel(self):
        self._resolve('cancelled')

    def action_attended(self):
        self._resolve('attended')

    def action_no_show(self):
        self._resolve('no_show')

    def action_enroll(self, batch_id):
        self.ensure_one()
        self._guard()
        require(batch_id, 'Choose a batch.')
        batch = self.env['gt.coaching.batch'].browse(int(batch_id))
        batch.check_access('read')
        i = self.inquiry_id
        enroll = self.env['gt.coaching.enrollment']
        old = enroll.search([('demo_id', '=', self.id)])
        if old:
            require(old.period_ids.sorted('start')[0].batch_id == batch, 'Already admitted to another batch.')
            return form(old)
        require(i.state == self.state == 'attended' and i.student_id and i.student_id.active, 'Record attendance and select a student.')
        batch._eligible(i.course_id)
        require(not enroll.search_count([('student_id', '=', i.student_id.id), ('course_id', '=', i.course_id.id),
                                         ('state', '=', 'active')]), 'Already enrolled in this course.')
        now = D.now()
        seq = self.env['ir.sequence'].sudo().search([('code', '=', 'gt.coaching'), ('company_id', '=', i.company_id.id)], limit=1)
        if not seq:
            seq = seq.create(dict(name='Admissions', company_id=i.company_id.id, code='gt.coaching', padding=6))
        row = enroll._clean().sudo()._insert(dict(name=seq.next_by_id(), company_id=i.company_id.id,
            student_id=i.student_id.id, inquiry_id=i.id, course_id=i.course_id.id, demo_id=self.id, admitted=now))
        row._open(batch, now)
        i._update_fields({'state': 'enrolled'})
        i._task()
        return form(row.with_env(self.env))


class Membership(models.Model):
    _name = 'gt.coaching.membership'
    _inherit = 'gt.coaching.record'
    _description = 'Membership period'
    _rec_name = 'batch_id'
    _order = 'start'
    enrollment_id = link('enrollment', required=True, index=True)
    batch_id = link('batch', required=True, index=True)
    start = D(required=True)
    end = D()
    _one = models.UniqueIndex('(enrollment_id) WHERE "end" IS NULL', 'Already assigned.')
    _span = models.Constraint('CHECK("end" IS NULL OR "end" > start)', 'Invalid period.')
    _distinct = models.Constraint('UNIQUE(enrollment_id,start)', 'Duplicate start.')

    def _auto_init(self):
        result = super()._auto_init()
        self.env.cr.execute("""CREATE OR REPLACE FUNCTION gt_check_period() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
            IF EXISTS (SELECT 1 FROM gt_coaching_membership m WHERE m.enrollment_id=NEW.enrollment_id
             AND m.id<>NEW.id AND tsrange(m.start,m."end") && tsrange(NEW.start,NEW."end")) THEN
             RAISE EXCEPTION 'Overlapping enrollment periods'; END IF;
            RETURN NEW; END $$;
            CREATE OR REPLACE TRIGGER gt_period BEFORE INSERT OR UPDATE ON gt_coaching_membership
            FOR EACH ROW EXECUTE FUNCTION gt_check_period()""")
        return result


class Enrollment(models.Model):
    _name = 'gt.coaching.enrollment'
    _inherit = 'gt.coaching.record'
    _description = 'Enrollment'
    name = C(required=True)
    student_id = M('res.partner', required=True, ondelete='restrict', check_company=True)
    course_id = link('course', required=True)
    inquiry_id = link('inquiry', required=True, groups=OPS)
    demo_id = link('demo', required=True, groups=OPS)
    admitted = D(required=True)
    state = choice('active completed')
    period_ids = fields.One2many('gt.coaching.membership', 'enrollment_id', groups=OPS)
    batch_id = M('gt.coaching.batch', compute='_current', groups=OPS)
    _demo = models.Constraint('UNIQUE(demo_id)', 'Demo already converted.')
    _inquiry = models.Constraint('UNIQUE(inquiry_id)', 'Inquiry already converted.')
    _number = models.Constraint('UNIQUE(company_id,name)', 'Duplicate enrollment number.')
    _active_student = models.UniqueIndex("(company_id,student_id,course_id) WHERE state='active'", 'Already enrolled.')

    @api.depends('period_ids.end')
    def _current(self):
        for r in self:
            r.batch_id = r._period().batch_id

    def _period(self):
        return self.period_ids.filtered(lambda p: not p.end)

    def _open(self, batch, now):
        p = self.env['gt.coaching.membership'].sudo()._insert(dict(
            company_id=self.company_id.id, enrollment_id=self.id, batch_id=batch.id, start=now))
        batch.invalidate_recordset(['available', 'occupied'])
        return p

    def _cut(self, now, target=None):
        p = self._period()
        require(self.state == 'active' and p and now > p.start, 'Wait one second after admission or transfer and retry.')
        batches = p.batch_id | target if target else p.batch_id
        sessions = self.env['gt.coaching.session'].sudo().search([
            ('batch_id', 'in', batches.ids), ('starts_at', '<=', now), ('ends_at', '>', now),
            ('state', '!=', 'cancelled')])
        require(not any(s.starts_at < now or s.attendance_ids or
                        self.env['gt.coaching.test'].sudo().search_count([('session_id', '=', s.id)])
                        for s in sessions), 'Wait until the affected class ends before retrying.')
        require(not self.env['gt.coaching.attendance'].sudo().search_count([
            ('enrollment_id', '=', self.id), ('session_id.starts_at', '>=', now)]),
            'The proposed boundary conflicts with recorded attendance.')
        p.sudo()._update_fields({'end': now})
        p.flush_recordset(['end'])
        p.batch_id.invalidate_recordset(['available', 'occupied'])

    def action_complete(self):
        self.ensure_one()
        self._guard()
        require(not self.env['gt.coaching.transfer'].search_count([
            ('enrollment_id', '=', self.id), ('state', '=', 'pending')]), 'Resolve the pending transfer first.')
        self._cut(D.now())
        self.sudo()._update_fields({'state': 'completed'})
