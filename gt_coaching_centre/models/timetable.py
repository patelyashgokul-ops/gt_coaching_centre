from datetime import timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import ValidationError


def _serialize(env):
    # A write, not just FOR UPDATE, forces stale REPEATABLE READ transactions
    # to retry. One stable settings row also covers faculty shared by companies.
    env.cr.execute("""
        UPDATE gt_coaching_settings SET write_date = write_date
        WHERE id = (SELECT min(id) FROM gt_coaching_settings)
    """)
    if not env.cr.rowcount:
        raise ValidationError(env._("Initialize Coaching Settings before scheduling."))


class ScheduleGuard(models.AbstractModel):
    _name = "gt.coaching.schedule.guard"
    _description = "Scheduling consistency checks"
    _check_company_auto = True

    @api.model_create_multi
    def create(self, vals_list):
        self.browse().check_access("create")
        _serialize(self.env)
        records = super().create(vals_list)
        records._validate_schedule()
        return records

    def write(self, vals):
        self.check_access("write")
        if "company_id" in vals and any(r.company_id.id != vals["company_id"] for r in self):
            raise ValidationError(self.env._("The scheduling company cannot change."))
        _serialize(self.env)
        result = super().write(vals)
        self._validate_schedule()
        return result

    def _validate_schedule(self):
        raise NotImplementedError

    def _check_bookings(self, field):
        self.env["gt.coaching.booking"].sudo().search([
            (field, "in", self.ids), ("state", "=", "scheduled"),
        ])._validate_schedule()


class Faculty(models.Model):
    _name = "gt.coaching.faculty"
    _inherit = ["gt.coaching.schedule.guard", "gt.coaching.master"]
    _description = "Faculty member"

    user_id = fields.Many2one("res.users", required=True, check_company=True, ondelete="restrict",
                              domain=[("share", "=", False)])
    subject_ids = fields.Many2many("gt.coaching.subject", check_company=True, required=True)
    _unique_user = models.Constraint("UNIQUE(company_id, user_id)", "This faculty user already has a profile.")

    def _validate_schedule(self):
        for teacher in self.with_context(active_test=False):
            user = teacher.user_id
            if teacher.active and (not user.active or user.share or not user.has_group("gt_coaching_centre.faculty")
                                   or not teacher.subject_ids or any(not s.active for s in teacher.subject_ids)):
                raise ValidationError(self.env._("Choose an active Faculty user and active teaching subjects."))
        self.env["gt.coaching.batch"].search([("faculty_ids", "in", self.ids), ("active", "=", True)])._validate_schedule()
        self._check_bookings("faculty_id")

    def write(self, vals):
        if "user_id" in vals and any(r.user_id.id != vals["user_id"] for r in self):
            raise ValidationError(self.env._("Create a separate faculty profile for another user."))
        return super().write(vals)


class Classroom(models.Model):
    _name = "gt.coaching.room"
    _inherit = ["gt.coaching.schedule.guard", "gt.coaching.master"]
    _description = "Classroom"

    capacity = fields.Integer(required=True)

    def _validate_schedule(self):
        if any(room.capacity <= 0 for room in self):
            raise ValidationError(self.env._("Room capacity must be positive."))
        self._check_bookings("room_id")


class Batch(models.Model):
    _name = "gt.coaching.batch"
    _inherit = ["gt.coaching.schedule.guard", "gt.coaching.master"]
    _description = "Course batch"

    course_id = fields.Many2one("gt.coaching.course", required=True, check_company=True, ondelete="restrict")
    faculty_ids = fields.Many2many("gt.coaching.faculty", required=True, check_company=True)
    start_date = fields.Date(required=True)
    end_date = fields.Date(required=True)
    capacity = fields.Integer(required=True)
    membership_ids = fields.One2many("gt.coaching.membership", "batch_id", readonly=True,
                                      groups="gt_coaching_centre.manager")
    occupied = fields.Integer(compute="_compute_seats", compute_sudo=True)
    available = fields.Integer(compute="_compute_seats", compute_sudo=True)

    @api.depends("capacity", "membership_ids.start", "membership_ids.end")
    def _compute_seats(self):
        now = fields.Datetime.now()
        # Count current periods in SQL without loading each batch's entire history.
        counts = {}
        if self.ids:
            counts = dict(self.env["gt.coaching.membership"]._read_group(
                [("batch_id", "in", self.ids), ("start", "<=", now),
                 "|", ("end", "=", False), ("end", ">", now)],
                ["batch_id"], ["__count"],
            ))
        for batch in self:
            if batch.id:
                batch.occupied = counts.get(batch, 0)
            else:
                # Unsaved forms may contain periods that are still in memory.
                batch.occupied = sum(m.start <= now and (not m.end or now < m.end) for m in batch.membership_ids)
            batch.available = batch.capacity - batch.occupied

    def _covers(self, start, end=None):
        self.ensure_one()
        zone = pytz.timezone(self.company_id.partner_id.tz or "UTC")
        first = pytz.UTC.localize(start).astimezone(zone).date()
        last = pytz.UTC.localize(end - timedelta(microseconds=1)).astimezone(zone).date() if end else first
        return self.start_date <= first <= last <= self.end_date

    def _validate_schedule(self):
        for batch in self.with_context(active_test=False):
            if batch.start_date > batch.end_date or batch.capacity <= 0 or batch.available < 0:
                raise ValidationError(self.env._("Check batch dates and enter a positive capacity covering occupied seats."))
            # A late administrative closure must still release a seat after the term ends.
            if any(not batch._covers(m.start, None if m.admission_id else m.end)
                   for m in batch.sudo().membership_ids):
                raise ValidationError(self.env._("Batch dates must cover all recorded membership periods."))
            if not batch.active:
                if batch.occupied:
                    raise ValidationError(self.env._("Close active memberships before archiving the batch."))
                continue
            if not batch.course_id.active or not batch.faculty_ids or any(
                not f.active or not (f.subject_ids & batch.course_id.subject_ids) for f in batch.faculty_ids
            ):
                raise ValidationError(self.env._("Assign active faculty who teach subjects on this active course."))
        self._check_bookings("batch_id")

    def write(self, vals):
        if "course_id" in vals and any(b.course_id.id != vals["course_id"] for b in self):
            raise ValidationError(self.env._("A batch cannot change course."))
        return super().write(vals)


class Membership(models.Model):
    _name = "gt.coaching.membership"
    _inherit = ["gt.coaching.schedule.guard", "coaching.report.export"]
    _description = "Batch membership period"
    _order = "start desc, id desc"

    batch_id = fields.Many2one("gt.coaching.batch", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="batch_id.company_id", store=True, index=True)
    student_id = fields.Many2one("coaching.student", required=True, check_company=True, ondelete="restrict")
    start = fields.Datetime(required=True, default=fields.Datetime.now)
    end = fields.Datetime()

    def write(self, vals):
        if set(vals) - {"end"} or not vals.get("end") or any(self.mapped("end")):
            raise ValidationError(self.env._("Only an open membership can be closed. Keep previous periods intact."))
        return super().write(vals)

    def _validate_schedule(self):
        for period in self:
            if (not period.batch_id.active or not period.student_id.active or period.start > fields.Datetime.now()
                    or (period.end and (period.end < period.start or period.end > fields.Datetime.now()
                                     or (period.end == period.start and not period.admission_id)))):
                raise ValidationError(self.env._("Use an active batch and student with a valid membership period."))
            domain = [("id", "!=", period.id), ("student_id", "=", period.student_id.id),
                      ("batch_id.course_id", "=", period.batch_id.course_id.id),
                      "|", ("end", "=", False), ("end", ">", period.start)]
            if period.end:
                domain.append(("start", "<", period.end))
            if self.search_count(domain, limit=1):
                raise ValidationError(self.env._("The student already has a membership for this course during that period."))
        self.batch_id._validate_schedule()


class Availability(models.Model):
    _name = "gt.coaching.availability"
    _inherit = ["gt.coaching.schedule.guard", "coaching.report.export"]
    _description = "Faculty availability"
    _order = "start, id"
    _rec_name = "faculty_id"

    faculty_id = fields.Many2one("gt.coaching.faculty", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="faculty_id.company_id", store=True, index=True)
    start = fields.Datetime(required=True)
    end = fields.Datetime(required=True)
    active = fields.Boolean(default=True)

    def write(self, vals):
        if "faculty_id" in vals and any(r.faculty_id.id != vals["faculty_id"] for r in self):
            raise ValidationError(self.env._("Create a new availability window for another faculty member."))
        return super().write(vals)

    def _validate_schedule(self):
        for window in self:
            if window.start >= window.end or (window.active and not window.faculty_id.active):
                raise ValidationError(self.env._("Choose active faculty and an end after the start."))
        self.faculty_id._check_bookings("faculty_id")


class Booking(models.Model):
    _name = "gt.coaching.booking"
    _inherit = ["gt.coaching.schedule.guard", "coaching.report.export"]
    _description = "Class session or demo reservation"
    _order = "start, id"

    name = fields.Char(compute="_compute_name")
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    kind = fields.Selection([("class", "Class"), ("demo", "Demo reservation")], required=True, default="class")
    batch_id = fields.Many2one("gt.coaching.batch", ondelete="restrict", check_company=True, index=True)
    course_id = fields.Many2one("gt.coaching.course", required=True, ondelete="restrict", check_company=True)
    subject_id = fields.Many2one("gt.coaching.subject", required=True, ondelete="restrict", check_company=True)
    faculty_id = fields.Many2one("gt.coaching.faculty", required=True, ondelete="restrict", check_company=True, index=True)
    room_id = fields.Many2one("gt.coaching.room", required=True, ondelete="restrict", check_company=True, index=True)
    start = fields.Datetime(required=True, index=True)
    end = fields.Datetime(required=True, index=True)
    state = fields.Selection([("scheduled", "Scheduled"), ("cancelled", "Cancelled")],
                             required=True, default="scheduled", copy=False)

    @api.depends("batch_id.name", "course_id.name", "subject_id.name", "state")
    def _compute_name(self):
        for slot in self:
            label = slot.batch_id.name or slot.course_id.name or ""
            slot.name = "%s · %s" % (label, slot.subject_id.name or "")
            if slot.state == "cancelled":
                slot.name = self.env._("Cancelled · %s", slot.name)

    @api.onchange("batch_id")
    def _onchange_batch(self):
        if self.batch_id:
            self.course_id = self.batch_id.course_id

    def _validate_schedule(self):
        for slot in self.with_context(active_test=False):
            batch, teacher = slot.batch_id, slot.faculty_id
            if slot.start >= slot.end:
                raise ValidationError(self.env._("The booking must end after it starts."))
            if slot.kind == "class" and not batch:
                raise ValidationError(self.env._("Select a batch for this class."))
            if batch and slot.course_id != batch.course_id:
                raise ValidationError(self.env._("The selected course must match the batch."))
            if slot.state == "cancelled":
                continue
            if not (slot.course_id.active and slot.subject_id.active and slot.room_id.active
                    and teacher.active and teacher.user_id.active
                    and teacher.user_id.has_group("gt_coaching_centre.faculty")
                    and slot.subject_id in slot.course_id.subject_ids and slot.subject_id in teacher.subject_ids):
                raise ValidationError(self.env._("Choose an active room and a subject taught by this faculty member on the course."))
            if batch:
                if not batch.active or teacher not in batch.faculty_ids or not batch._covers(slot.start, slot.end):
                    raise ValidationError(self.env._("Check batch dates, status and assigned faculty."))
                if slot.room_id.capacity < batch.capacity:
                    raise ValidationError(self.env._("Choose a room large enough for the full batch capacity."))
            if not self.env["gt.coaching.availability"].sudo().search_count([
                ("active", "=", True), ("faculty_id", "=", teacher.id),
                ("start", "<=", slot.start), ("end", ">=", slot.end),
            ], limit=1):
                raise ValidationError(self.env._("The entire booking must fit an active faculty availability window."))
            # Check the same staff identity across companies without disclosing the competing booking.
            resources = [fields.Domain("faculty_id.user_id", "=", teacher.user_id.id),
                         fields.Domain("room_id", "=", slot.room_id.id)]
            if batch:
                resources.append(fields.Domain("batch_id", "=", batch.id))
            overlapping = fields.Domain([
                ("id", "!=", slot.id), ("state", "=", "scheduled"),
                ("start", "<", slot.end), ("end", ">", slot.start),
            ]) & fields.Domain.OR(resources)
            if self.sudo().search_count(overlapping, limit=1):
                raise ValidationError(self.env._("Faculty, batch or classroom already booked during this time."))


class Course(models.Model):
    _inherit = "gt.coaching.course"

    def write(self, vals):
        if not {"subject_ids", "active"} & vals.keys():
            return super().write(vals)
        self.check_access("write")
        _serialize(self.env)
        result = super().write(vals)
        self.env["gt.coaching.batch"].search([("course_id", "in", self.ids), ("active", "=", True)])._validate_schedule()
        self.env["gt.coaching.booking"].search([("course_id", "in", self.ids), ("state", "=", "scheduled")])._validate_schedule()
        return result


class Subject(models.Model):
    _inherit = "gt.coaching.subject"

    def _check_archive(self):
        _serialize(self.env)
        super()._check_archive()
        if self.env["gt.coaching.faculty"].search_count([("subject_ids", "in", self.ids)], limit=1):
            raise ValidationError(self.env._("Remove this subject from active faculty profiles first."))
