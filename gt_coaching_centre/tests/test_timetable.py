from datetime import timedelta
from uuid import uuid4

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, new_test_user


def setup_academy(env):
    """Create a fictional schedule in an isolated test transaction."""
    company = env["res.company"].create({"name": f"GPSC timetable test centre {uuid4().hex[:12]}"})
    users = [new_test_user(
        env, login=f"schedule_{company.id}_{key}", groups="gt_coaching_centre." + role,
        context={"no_reset_password": True}, company_id=company.id, company_ids=[Command.set(company.ids)],
    ) for key, role in (("manager", "manager"), ("mehul", "faculty"), ("second", "faculty"))]
    staff = env["gt.coaching.course"].with_user(users[0]).with_context(allowed_company_ids=company.ids).env
    category = staff["gt.coaching.category"].create({"name": "Civil service", "code": "CS"})
    subject = staff["gt.coaching.subject"].create({"name": "General Knowledge", "code": "GK"})
    subjects = [Command.set(subject.ids)]
    course = staff["gt.coaching.course"].create({
        "name": "GPSC Foundation", "code": "GPSC", "category_id": category.id,
        "subject_ids": subjects, "duration_months": 6, "standard_fee": 30000,
    })
    teachers = staff["gt.coaching.faculty"].create([
        {"name": name, "user_id": user.id, "subject_ids": subjects, "code": code}
        for user, name, code in zip(users[1:], ("Mehul Shah", "Other Faculty"), ("MS", "OF"))
    ])
    windows = staff["gt.coaching.availability"].create([
        {"faculty_id": t.id, "start": "2028-01-03 07:00:00", "end": "2028-01-03 20:00:00"}
        for t in teachers
    ])
    rooms = staff["gt.coaching.room"].create([
        {"name": "Room " + code, "code": code, "capacity": 40} for code in ("R1", "R2")
    ])
    batches = staff["gt.coaching.batch"].create([
        {"name": name, "code": code, "capacity": 40, "faculty_ids": [Command.set(teachers.ids)],
         "start_date": "2028-01-01", "end_date": "2028-06-30", "course_id": course.id}
        for name, code in (("GPSC Morning A", "A"), ("GPSC Evening B", "B"))
    ])
    vals = {"faculty_id": teachers[0].id, "batch_id": batches[0].id, "room_id": rooms[0].id,
            "course_id": course.id, "subject_id": subject.id,
            "start": "2028-01-03 08:00:00", "end": "2028-01-03 09:00:00"}
    return staff, teachers, rooms, batches, windows, vals


class TestTimetable(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff, cls.teachers, cls.rooms, cls.batches, cls.windows, cls.vals = setup_academy(cls.env)
        cls.slots = cls.staff["gt.coaching.booking"]

    def test_each_conflict_and_adjacent(self):
        self.slots.create(self.vals)
        alternate = dict(self.vals, batch_id=self.batches[1].id, faculty_id=self.teachers[1].id,
                         room_id=self.rooms[1].id, start="2028-01-03 08:30:00")
        for field in ("batch_id", "faculty_id", "room_id"):
            with self.assertRaisesRegex(ValidationError, "already booked"):
                self.slots.create({**alternate, field: self.vals[field]})
        self.slots.create(alternate)
        self.slots.create(dict(self.vals, start="2028-01-03 09:00:00", end="2028-01-03 10:00:00"))

    def test_demo_cancel_reschedule(self):
        demo = self.slots.create(dict(self.vals, kind="demo", batch_id=False))
        for change in ({"room_id": self.rooms[1].id}, {"faculty_id": self.teachers[1].id}):
            with self.assertRaises(ValidationError):
                self.slots.create({**self.vals, **change})
        demo.state = "cancelled"
        self.slots.create(self.vals)
        with self.assertRaises(ValidationError):
            demo.state = "scheduled"
        demo.write({"start": "2028-01-03 10:00:00", "end": "2028-01-03 11:00:00", "state": "scheduled"})
        with self.assertRaises(ValidationError):
            demo.write({"start": self.vals["start"]})
        self.assertEqual(demo.start.hour, 10)

    def test_invalid_schedule_and_resource_changes(self):
        subject = self.staff["gt.coaching.subject"].create({"name": "Other", "code": "OTH"})
        for changes in ({"end": self.vals["start"]}, {"start": "2028-01-03 06:00:00"},
                        {"subject_id": subject.id}, {"batch_id": False}):
            with self.assertRaises(ValidationError):
                self.slots.create({**self.vals, **changes})
        self.rooms[1].capacity = 39
        with self.assertRaises(ValidationError):
            self.slots.create(dict(self.vals, room_id=self.rooms[1].id))
        self.slots.create(self.vals)
        for record, vals in (
            (self.rooms[0], {"capacity": 39}), (self.rooms[0], {"active": False}),
            (self.batches[0], {"start_date": "2028-01-05"}), (self.batches[0], {"capacity": 41}),
            (self.batches[0], {"faculty_ids": [Command.unlink(self.teachers[0].id)]}),
            (self.windows[0], {"active": False}), (self.teachers[0], {"active": False}),
            (self.batches[0].course_id, {"subject_ids": [Command.clear()]}),
        ):
            with self.assertRaises(ValidationError):
                record.write(vals)

    def test_form_and_faculty_calendar(self):
        form = Form(self.slots)
        form.batch_id = self.batches[0]
        self.assertEqual(form.course_id, self.batches[0].course_id)
        form.subject_id = self.batches[0].course_id.subject_ids
        form.faculty_id = self.teachers[0]
        form.room_id = self.rooms[0]
        form.start = fields.Datetime.to_datetime(self.vals["start"])
        form.end = fields.Datetime.to_datetime(self.vals["end"])
        own = form.save()
        other = self.slots.create(dict(self.vals, batch_id=self.batches[1].id, faculty_id=self.teachers[1].id,
                                       room_id=self.rooms[1].id))
        faculty = self.slots.with_user(self.teachers[0].user_id)
        self.assertEqual(faculty.search([]), own)
        self.assertEqual(self.batches.with_user(self.teachers[0].user_id)[0].available, 40)
        self.assertEqual(faculty.env["gt.coaching.availability"].search([]), self.windows[0])
        with self.assertRaises(AccessError):
            faculty.env["gt.coaching.membership"].search([])
        self.assertIn('date_start="start"', faculty.get_view(view_type="calendar")["arch"])
        with self.assertRaises(AccessError):
            faculty.browse(other.id).read(["start"])
        with self.assertRaises(AccessError):
            faculty.browse(own.id).write({"state": "cancelled"})
        self.assertEqual(fields.Datetime.context_timestamp(own.with_context(tz="Asia/Kolkata"), own.start).hour, 13)

    def test_membership_counts(self):
        batch = self.batches[0]
        batch.write({"capacity": 1, "start_date": "2020-01-01", "end_date": "2099-01-01"})
        students = self.staff["coaching.student"].create([{"name": n, "phone": "123"} for n in ("One", "Two")])
        now = fields.Datetime.now()
        periods = self.staff["gt.coaching.membership"]
        vals = {"batch_id": batch.id, "student_id": students[0].id, "start": now - timedelta(days=3)}
        with self.assertRaises(AccessError):
            periods.create(vals)
        periods.sudo().create(dict(vals, end=now - timedelta(days=2)))
        self.assertEqual(batch.available, 1)
        active = periods.sudo().create(dict(vals, start=now - timedelta(days=1)))
        self.assertEqual((batch.occupied, batch.available), (1, 0))
        with self.assertRaises(ValidationError):
            periods.sudo().create(dict(vals, student_id=students[1].id))
        with self.assertRaises(ValidationError):
            batch.action_archive()
        with self.assertRaises(ValidationError):
            active.write({"student_id": students[1].id})
        active.end = now
        with self.assertRaises(ValidationError):
            active.write({"end": False})
        self.assertEqual((batch.occupied, batch.available), (0, 1))

    def test_boundaries(self):
        for changes in ({"capacity": 0}, {"end_date": "2027-12-01"}):
            with self.assertRaises(ValidationError):
                self.batches[0].write(changes)
        company = self.env["res.company"].create({"name": "Separate academy"})
        room = self.env["gt.coaching.room"].create({"company_id": company.id, "code": "R1",
                                                    "name": "Outside", "capacity": 40})
        with self.assertRaises(UserError):
            self.slots.sudo().create(dict(self.vals, room_id=room.id))
        with self.assertRaises(AccessError):
            room.with_user(self.staff.user).read(["name"])

    def test_assignment_and_revalidation(self):
        with self.assertRaises(ValidationError):
            self.staff["gt.coaching.faculty"].create({
                "name": "Wrong role", "code": "WR", "user_id": self.staff.uid,
                "subject_ids": [Command.set(self.teachers[0].subject_ids.ids)],
            })
        self.batches[0].write({"faculty_ids": [Command.set(self.teachers[1].ids)]})
        with self.assertRaises(ValidationError):
            self.slots.create(self.vals)
        self.batches[0].action_archive()
        with self.assertRaises(ValidationError):
            self.slots.create(dict(self.vals, faculty_id=self.teachers[1].id))
        self.batches[0].action_unarchive()
        with self.assertRaises(ValidationError):
            self.windows[0].write({"end": self.windows[0].start})

    def test_multi_create_rollback(self):
        with self.assertRaises(ValidationError):
            self.slots.create([self.vals, dict(self.vals, kind="demo", batch_id=False)])
        self.assertFalse(self.slots.search_count([("room_id", "=", self.rooms[0].id)]))

    def test_acceptance_clock_and_window(self):
        self.windows[0].write({"start": self.vals["start"], "end": "2028-01-03 10:00:00"})
        slot = self.slots.create(self.vals)
        with self.assertRaises(ValidationError):
            slot.write({"start": "2028-01-03 09:30:00", "end": "2028-01-03 10:30:00"})
        self.assertEqual(slot.start.hour, 8)
        slot.state = "cancelled"
        replacement = self.slots.create(self.vals)
        self.assertNotEqual(replacement, slot)
        self.assertEqual(slot.state, "cancelled")
        self.windows[1].write({"start": "2028-01-03 02:00:00"})
        early = self.slots.create(dict(self.vals, faculty_id=self.teachers[1].id,
                                       start="2028-01-03 02:30:00", end="2028-01-03 03:30:00"))
        for user, tz, time in [(self.staff.user, "UTC", "02:30"),
                               (self.teachers[1].user_id, "Asia/Kolkata", "08:00")]:
            record = early.with_user(user).with_context(tz=tz)
            self.assertEqual(fields.Datetime.context_timestamp(record, record.start).strftime("%H:%M"), time)
            self.assertEqual((record.end - record.start).total_seconds(), 3600)
        for changes in (dict(start="2028-01-03 10:00:00"),
                        dict(start="2027-12-31 08:00:00", end="2027-12-31 09:00:00")):
            with self.assertRaises(ValidationError):
                self.slots.create(dict(self.vals, **changes))

    def test_acceptance_faculty_requirements(self):
        inactive = new_test_user(self.env, login=f"retired_{self.staff.company.id}",
                                 groups="gt_coaching_centre.faculty", company_id=self.staff.company.id,
                                 company_ids=[Command.set(self.staff.company.ids)], context={"no_reset_password": True})
        inactive.active = False
        with self.assertRaises(ValidationError):
            self.staff["gt.coaching.faculty"].create({
                "name": "Inactive", "user_id": inactive.id, "code": "INACTIVE",
                "subject_ids": [Command.set(self.teachers[0].subject_ids.ids)]})
        extra = self.staff["gt.coaching.subject"].create({"name": "Literature", "code": "LIT"})
        self.batches[0].course_id.write({"subject_ids": [Command.link(extra.id)]})
        with self.assertRaises(ValidationError):
            self.slots.create(dict(self.vals, subject_id=extra.id))
