from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase

from .test_timetable import setup_academy


class TestAttendance(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff, cls.teachers, _, cls.batches, _, cls.vals = setup_academy(cls.env)
        cls.teacher, cls.other = [teacher.user_id for teacher in cls.teachers]
        cls.batches.write({"start_date": "2020-01-01", "end_date": "2099-12-31"})
        cls.start = datetime(2028, 1, 3, 8)
        cls.slots = cls.staff["gt.coaching.booking"]
        cls.students = cls.staff["coaching.student"].create([
            {"name": "Aryan Patel", "phone": "5550180"}, {"name": "Riya Shah", "phone": "5550181"},
        ])
        cls.admissions = cls.staff["coaching.admission"].create([
            {"student_id": s.id, "course_id": cls.vals["course_id"],
             "batch_id": cls.vals["batch_id"], "agreed_fee": 30000} for s in cls.students
        ])
        with patch.object(fields.Datetime, "now", return_value=cls.start):
            for admission in cls.admissions:
                admission.action_confirm()

    def setUp(self):
        super().setUp()
        timer = patch.object(fields.Datetime, "now", return_value=self.start + timedelta(hours=9))
        self.now = timer.start()
        self.addCleanup(timer.stop)

    def slot(self, n=0, **changes):
        start = self.start + timedelta(minutes=10*n)
        return self.slots.create(dict(self.vals, start=start, end=start + timedelta(minutes=10), **changes))

    def load(self, slot):
        action = slot.with_user(self.teacher).action_attendance()
        return self.staff["coaching.register"].with_user(self.teacher).browse(action["res_id"])

    def test_mark_form_and_bulk(self):
        slot = self.slot()
        register = self.load(slot)
        self.assertEqual(register, self.load(slot))
        self.assertEqual(len(register.line_ids), 2)
        with Form(register) as form:
            with form.line_ids.edit(0) as line:
                chosen = line.name
                line.mark = "late"
        with self.assertRaises(ValidationError):
            register.action_confirm()
        register.with_context(bulk_mark="absent").action_fill()
        chosen_line = register.line_ids.filtered(lambda line: line.name == chosen)
        other_line = register.line_ids - chosen_line
        self.assertEqual((chosen_line.mark, other_line.mark), ("late", "absent"))
        self.assertEqual(register.line_ids.mapped("rate"), ["N/A", "N/A"])
        register.action_confirm()
        self.assertEqual((chosen_line.rate, other_line.rate), ("100.00%", "0.00%"))
        self.assertEqual(register.confirmed_by, self.teacher)

    def test_eligibility_and_frozen_roster(self):
        self.now.return_value = self.start + timedelta(minutes=10)
        self.admissions[0]._close("completed", "Course ended")
        first = self.load(self.slot())
        second = self.load(self.slot(1))
        self.assertEqual(len(first.line_ids), 2)
        self.assertEqual(second.line_ids.name, "Riya Shah")
        self.assertEqual(first.sudo().line_ids.membership_id, self.admissions.membership_ids)
        self.assertEqual(first.line_ids.batch_id, self.batches[0])
        with self.assertRaises(ValidationError):
            self.load(self.slot(-1))

    def test_session_rules(self):
        with self.assertRaises(ValidationError):
            self.load(self.slot(55))
        with self.assertRaises(ValidationError):
            self.load(self.slot(state="cancelled"))
        with self.assertRaises(ValidationError):
            self.load(self.slot(kind="demo"))
        slot = self.slot(1)
        with self.assertRaises(AccessError):
            slot.with_user(self.other).action_attendance()
        with self.assertRaises(AccessError):
            slot.action_attendance()

    def test_protected_schedule_and_duplicates(self):
        slot = self.slot()
        register = self.load(slot)
        for vals in ({"state": "cancelled"}, {"faculty_id": self.teachers[1].id},
                     {"start": self.start + timedelta(minutes=2)}, {"batch_id": self.batches[1].id}):
            with self.assertRaises(ValidationError):
                slot.write(vals)
        with self.assertRaises(ValidationError):
            register.write({"line_ids": [Command.create({"name": "Extra"})]})
        with self.assertRaises(AccessError):
            register.line_ids[0].copy()
        with self.assertRaises(AccessError):
            register.line_ids.unlink()
        with self.assertRaises(ValidationError):
            register.line_ids.write({"name": "Extra"})

    def test_access_and_report(self):
        register = self.load(self.slot())
        lines = register.line_ids
        with self.assertRaises(AccessError):
            lines.with_user(self.other).read(["name"])
        with self.assertRaises(AccessError):
            lines.with_user(self.other).write({"mark": "present"})
        with self.assertRaises(AccessError):
            lines.read(["admission_id"])
        with self.assertRaises(AccessError):
            lines.with_user(self.staff.user).write({"mark": "late"})
        with self.assertRaises(AccessError):
            lines.with_context(allowed_company_ids=self.env.company.ids).read(["name"])
        register.action_fill("present")
        register.action_confirm()
        report = self.staff["ir.actions.report"]
        for user in (self.staff.user, self.teacher):
            html, _ = report.with_user(user)._render_qweb_html("gt_coaching_centre.print_attendance", lines.ids)
            self.assertIn(b"Aryan Patel", html)
            self.assertIn(b"100.00%", html)
        with self.assertRaises(AccessError):
            report.with_user(self.other)._render_qweb_html("gt_coaching_centre.print_attendance", lines.ids)

    def test_manager_correction(self):
        register = self.load(self.slot())
        register.action_fill("excused")
        register.action_confirm()
        line = register.line_ids[0]
        self.assertEqual(line.rate, "N/A")
        with self.assertRaises(ValidationError):
            line.mark = "present"
        with self.assertRaises(AccessError):
            line.action_correct()
        manager = line.with_user(self.staff.user)
        action = manager.action_correct()
        wizard = self.staff[action["res_model"]].with_context(**action["context"]).create({
            "mark": "late", "reason": " ",
        })
        with self.assertRaises(ValidationError):
            wizard.action_apply()
        wizard.reason = "Reviewed sign-in sheet"
        with self.assertRaises(AccessError):
            wizard.with_context(allowed_company_ids=self.env.company.ids).action_apply()
        wizard.action_apply()
        self.assertEqual(line.rate, "100.00%")
        event = self.staff["coaching.attendance.event"].search([("line_id", "=", line.id)])
        self.assertTrue(event.create_date)
        self.assertEqual((event.before, event.after, event.actor_id, event.reason),
                         ("excused", "late", self.staff.user, wizard.reason))
        with self.assertRaises(AccessError):
            event.write({"reason": "Changed"})

    def test_percentages(self):
        marks = ["present"] * 22 + ["late", "absent", "absent"]
        second = ["present"] * 8 + ["absent"] + ["excused"] * 16
        for i, (a, b) in enumerate(zip(marks, second)):
            register = self.load(self.slot(i))
            register.line_ids[0].mark = a
            register.line_ids[1].mark = b
            register.action_confirm()
            if i == 9:
                self.assertEqual(register.line_ids[1].rate, "88.89%")
        draft = self.load(self.slot(25))
        draft.action_fill("absent")
        self.assertEqual(register.line_ids.mapped("rate"), ["92.00%", "88.89%"])

    def test_acceptance_roster_and_corrections(self):
        students = self.staff["coaching.student"].create([
            {"name": f"Extra {n}", "phone": f"5550{n}"} for n in range(3)
        ])
        for n, student in enumerate(students):
            self.now.return_value = self.start + timedelta(minutes=1 if n == 2 else 0)
            admission = self.staff["coaching.admission"].create({
                "student_id": student.id, "course_id": self.vals["course_id"],
                "batch_id": self.vals["batch_id"], "agreed_fee": 30000,
            })
            admission.action_confirm()
        slot = self.slot()
        register = self.load(slot)
        lines = register.line_ids
        self.assertEqual(len(lines), 4)
        self.assertNotIn(admission, lines.sudo().admission_id)
        with self.assertRaises((AccessError, ValidationError)):
            register.copy()
        with self.assertRaises((AccessError, ValidationError)):
            lines[0].copy({"admission_id": admission.id})
        lines[0].mark = "late"
        register.action_fill("present")
        lines[2].mark = "absent"
        lines[3].mark = "excused"
        self.assertEqual(lines.mapped("mark"), ["late", "present", "absent", "excused"])
        with self.assertRaises(AccessError):
            register.with_user(self.other).action_confirm()
        register.action_confirm()
        for vals in ({"state": "cancelled"}, {"start": self.start + timedelta(minutes=2)},
                     {"batch_id": self.batches[1].id}):
            with self.assertRaises(ValidationError):
                slot.write(vals)
        for line, replacement in ((lines[2], "present"), (lines[3], "absent"), (lines[3], "late")):
            before = line.mark
            with self.assertRaises(ValidationError):
                line.mark = replacement
            manager = line.with_user(self.staff.user)
            action = manager.action_correct()
            correction = self.staff[action["res_model"]].with_context(**action["context"]).create({
                "mark": replacement, "reason": " ",
            })
            with self.assertRaises(ValidationError):
                correction.action_apply()
            correction.reason = "Verified roster"
            correction.action_apply()
            event = self.staff["coaching.attendance.event"].search([
                ("line_id", "=", line.id), ("after", "=", replacement)])
            self.assertEqual((event.before, event.actor_id, event.reason, line.mark),
                             (before, self.staff.user, correction.reason, replacement))
            self.assertTrue(event.create_date)
            with self.assertRaises(AccessError):
                event.with_user(self.other).read(["reason"])
