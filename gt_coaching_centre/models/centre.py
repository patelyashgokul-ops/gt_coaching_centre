# Copyright 2026 Golok Technology. See LICENSE.
from datetime import timezone
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

PREFIX = 'gt_coaching_centre.'
M = fields.Many2one
D = fields.Datetime
C = fields.Char
G = PREFIX + 'manager'
F = PREFIX + 'finance'
OPS = G + ',' + PREFIX + 'counselor'


def link(model, **kw):
    return M('gt.coaching.' + model, ondelete='restrict', check_company=True, **kw)


def choice(names):
    return fields.Selection([(x, x.replace('_', ' ').title()) for x in names.split()],
                            default=names.split()[0], required=True)


def today(company):
    return D.now().replace(tzinfo=timezone.utc).astimezone(ZoneInfo(company.partner_id.tz or 'UTC')).date()


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def staff(user, company, roles):
    u = user.sudo()
    require(u.active and not u.share and company in u.company_ids and
            any(u.has_group(PREFIX + role) for role in roles.split()),
            'Choose active internal staff with the required coaching role in this company.')


def lock(env):
    # One write fence for the pilot. Under REPEATABLE READ a stale contender
    # gets a serialization failure and Odoo retries the entire request.
    env.cr.execute("UPDATE ir_model_data SET name=name WHERE module='gt_coaching_centre' AND name='manager'")
    require(env.cr.rowcount == 1, 'Missing coaching security configuration.')


def form(row):
    row.check_access('read')
    return dict(type='ir.actions.act_window', res_model=row._name, res_id=row.id,
                views=[(False, 'form')], target='current')


class Record(models.AbstractModel):
    _name = 'gt.coaching.record'
    _description = 'Protected coaching record'
    _check_company_auto = True
    _inputs = ''
    _changes = ''
    _roles = 'manager'

    company_id = M('res.company', required=True, default=lambda s: s.env.company, index=True)

    def _guard(self, roles=None):
        if not self.env.user.active or self.env.user.share:
            raise AccessError('Active internal staff access is required.')
        if not any(self.env.user.has_group(PREFIX + r) for r in (roles or self._roles).split()):
            raise AccessError('Your coaching role does not permit this action.')
        lock(self.env)
        self.check_access('read')
        for row in self:
            require(row.company_id in self.env.companies, 'Select the correct company.')

    def _clean(self):
        return self.with_context({}, allowed_company_ids=self.env.companies.ids, lang=self.env.lang, tracking_disable=True, mail_create_nosubscribe=True)

    @api.model_create_multi
    def create(self, vals_list):
        self._guard()
        require(len({v.get('company_id', self.env.company.id) for v in vals_list}) <= 1,
                'Create records for one company at a time.')
        for vals in vals_list:
            require(vals.get('company_id', self.env.company.id) in self.env.companies.ids, 'Enable the company first.')
            if not self._inputs or set(vals) - set(self._inputs.split() + ['company_id']):
                raise AccessError('Use the coaching workflow to create this record.')
        rows = self._insert(vals_list)
        rows._validate()
        return rows

    def _insert(self, vals):
        rows = super(Record, self._clean()).create(vals)
        rows._check_company()
        return rows.with_env(self.env)

    def write(self, vals):
        self._guard()
        require(len(self.company_id) <= 1, 'Edit records in one company at a time.')
        if not self._changes or set(vals) - set(self._changes.split()):
            raise AccessError('This information is protected. Use the workflow buttons.')
        self._update_fields(vals)
        self._validate()
        return True

    def _update_fields(self, vals):
        super(Record, self._clean()).write(vals)
        self._check_company()

    def copy(self, default=None):
        raise UserError('Create a new record through the coaching workflow.')

    def _validate(self):
        pass

    @api.ondelete(at_uninstall=False)
    def _keep_history(self):
        raise UserError('Keep the history. Close or cancel the record instead.')

    def _task(self, user=None, deadline=None):
        self.ensure_one()
        activity = self._clean().sudo().with_context(mail_activity_quick_update=True)
        old = activity.task_id.exists()
        if old and (old.res_model != self._name or old.res_id != self.id or not old.automated):
            old = old.browse()
        if not user:
            old.unlink()
            return
        vals = dict(user_id=user.id, date_deadline=deadline or today(self.company_id))
        if old:
            old.write(vals)
        else:
            task = activity.activity_schedule('mail.mail_activity_data_todo', **vals)
            activity._update_fields({'task_id': task.id})


class Configuration(models.AbstractModel):
    _name = 'gt.coaching.configuration'
    _inherit = 'gt.coaching.record'
    _description = 'Centre configuration'
    _inputs = 'name code manager_id active'
    _changes = _inputs

    name = C(required=True)
    code = C(required=True)
    manager_id = M('res.users', required=True, check_company=True, default=lambda s: s.env.user, groups=OPS)
    active = fields.Boolean(default=True)
    state = choice('draft running closed')
    _code = models.Constraint('UNIQUE(company_id,code)', 'Use a different code within this company.')

    def _validate(self):
        for r in self:
            staff(r.manager_id, r.company_id, 'manager')
            require(r.name.strip() and r.code.strip(), 'Enter a name and code.')
            require(r.active or r.state == 'closed', 'Close before archiving.')

    def action_start(self):
        self.ensure_one()
        self._guard()
        require(self.state == 'draft' and self.active, 'Start an active draft.')
        self._update_fields({'state': 'running'})
        self._validate()

    def action_close(self):
        self.ensure_one()
        self._guard()
        require(self.state == 'running', 'Close a running record.')
        self._can_close()
        self._update_fields({'state': 'closed'})


class Course(models.Model):
    _name = 'gt.coaching.course'
    _inherit = 'gt.coaching.configuration'
    _description = 'Course'
    batch_ids = fields.One2many('gt.coaching.batch', 'course_id')

    def _can_close(self):
        require(not self.env['gt.coaching.batch'].search_count([
            ('course_id', '=', self.id), ('state', '!=', 'closed')]), 'Close the batches first.')


class Batch(models.Model):
    _name = 'gt.coaching.batch'
    _inherit = 'gt.coaching.configuration'
    _description = 'Batch'
    _inputs = Configuration._inputs + ' course_id start_date end_date faculty_id capacity'
    _changes = _inputs

    course_id = link('course', required=True)
    start_date = fields.Date(required=True)
    end_date = fields.Date(required=True)
    faculty_id = M('res.users', required=True, check_company=True)
    tz = C(compute='_seats')
    capacity = fields.Integer(required=True, default=20)
    occupied = fields.Integer(compute='_seats', groups=OPS)
    available = fields.Integer(compute='_seats', groups=OPS)
    _dates = models.Constraint('CHECK(start_date <= end_date AND capacity > 0)', 'Check dates and seat limit.')

    def _count(self):
        return self.env['gt.coaching.membership'].sudo().search_count([
            ('batch_id', '=', self.id), ('end', '=', False)])

    def _seats(self):
        for b in self:
            b.tz = b.company_id.partner_id.tz or 'UTC'
            b.occupied = b._count() if b.id else 0
            b.available = b.capacity - b.occupied

    def _validate(self):
        super()._validate()
        for b in self:
            staff(b.faculty_id, b.company_id, 'faculty')
            require(b.capacity >= b._count(), 'Seat limit is below current occupancy.')
            if b.state == 'running':
                require(b.course_id.active and b.course_id.state == 'running', 'Start the course first.')

    def write(self, vals):
        self._guard()
        if set(vals) & {'course_id', 'start_date', 'end_date', 'faculty_id'}:
            require(all(b.state == 'draft' for b in self), 'Only draft batches can be rescheduled.')
        return super().write(vals)

    def _can_close(self):
        require(not self._count(), 'Complete or transfer all students before closing.')
        require(not self.env['gt.coaching.session'].search_count([
            ('batch_id', '=', self.id), ('state', '=', 'planned')]), 'Resolve planned classes first.')

    def _eligible(self, course, seat=True):
        self.check_access('read')
        require(self.active and self.state == self.course_id.state == 'running' and
                self.course_id == course and self.company_id == course.company_id and
                self.start_date <= today(self.company_id) <= self.end_date,
                'Select a running batch in the same course and company within its dates.')
        if seat:
            require(self._count() < self.capacity, 'Batch full. Select another batch.')
