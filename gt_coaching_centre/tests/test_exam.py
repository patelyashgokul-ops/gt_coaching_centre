from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, new_test_user

from .test_timetable import setup_academy


class TestExam(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff, cls.teachers, _, cls.batches, _, cls.vals = setup_academy(cls.env)
        cls.teacher, cls.other = [teacher.user_id for teacher in cls.teachers]
        cls.batches.write({"start_date": "2020-01-01", "end_date": "2099-12-31"})
        cls.start = datetime(2028, 1, 3, 8)
        cls.coordinator = new_test_user(
            cls.env, login=f"exam_{cls.staff.company.id}", groups="gt_coaching_centre.exam",
            context={"no_reset_password": True}, company_id=cls.staff.company.id,
            company_ids=[Command.set(cls.staff.company.ids)],
        )
        cls.exams = cls.staff["coaching.exam"].with_user(cls.coordinator)
        cls.kind = cls.exams.env["coaching.test.type"].create({"name": "Monthly", "code": "MT"})
        cls.schedule = {key: cls.vals[key] for key in ("batch_id", "course_id", "subject_id", "faculty_id")}
        cls.schedule.update(name="GPSC monthly", type_id=cls.kind.id, start=cls.start, maximum=100, threshold=40)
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

    def conduct(self, **changes):
        exam = self.exams.create(dict(self.schedule, **changes))
        exam.action_conduct()
        return exam, exam.result_ids.with_user(self.teacher)

    def test_form_and_bulk_entry(self):
        with Form(self.exams) as form:
            form.name = "Monthly evaluation"
            form.type_id = self.kind
            form.course_id = self.batches[0].course_id.with_user(self.coordinator)
            form.batch_id = self.batches[0].with_user(self.coordinator)
            form.subject_id = self.staff["gt.coaching.subject"].browse(self.vals["subject_id"]).with_user(self.coordinator)
            form.faculty_id = self.teachers[0].with_user(self.coordinator)
            form.start = self.start
            form.maximum = 50
            form.threshold = 20
        exam = form.record
        exam.action_conduct()
        action = exam.with_user(self.teacher).action_marks()
        lines = self.staff["coaching.result"].with_user(self.teacher).search(action["domain"])
        self.assertEqual(len(lines), 2)
        lines.write({"entry": "36"})
        self.assertEqual(lines.mapped("rate"), ["72.00%", "72.00%"])
        self.assertEqual(lines.mapped("outcome"), ["pass", "pass"])
        exam.action_review()
        for user in (self.teacher, self.staff.user):
            with self.assertRaises(AccessError):
                exam.with_user(user).action_publish()
        exam.action_publish()
        self.assertEqual((exam.reviewed_by, exam.published_by), (self.coordinator, self.coordinator))
        self.assertTrue(exam.published_at)

    def test_threshold_and_review(self):
        exam, lines = self.conduct()
        lines[0].entry = "40"
        lines[1].entry = "39"
        self.assertEqual(lines.mapped("outcome"), ["pass", "fail"])
        with self.assertRaises(ValidationError):
            exam.action_publish()
        exam.action_review()
        with self.assertRaises(ValidationError):
            lines.write({"entry": "100"})
        exam.action_return()
        self.assertFalse(exam.reviewed_by)
        lines[0].entry = "40.5"
        exam.action_review()
        exam.action_publish()
        with self.assertRaises(ValidationError):
            exam.action_return()
        with self.assertRaises(ValidationError):
            lines[0].entry = "42"

    def test_missing_zero_absence(self):
        exam, lines = self.conduct()
        lines[0].entry = "0"
        self.assertEqual(lines.mapped("outcome"), ["fail", "missing"])
        self.assertEqual(lines.mapped("rate"), ["0.00%", "N/A"])
        with self.assertRaises(ValidationError):
            exam.action_review()
        lines[1].entry = "a"
        self.assertEqual(lines[1].outcome, "absent")
        self.assertEqual(lines[1].rate, "N/A")
        exam.action_review()
        exam.action_publish()

    def test_invalid_schedule(self):
        for changes in ({"maximum": 0}, {"maximum": -5}, {"threshold": -1}, {"threshold": 101},
                        {"start": datetime(2019, 1, 1)}, {"state": "published"}):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.exams.create(dict(self.schedule, **changes))
        exam = self.exams.with_context(default_state="published").create(self.schedule)
        self.assertEqual(exam.state, "scheduled")
        self.batches[0].write({"faculty_ids": [Command.set(self.teachers[1].ids)]})
        with self.assertRaises(ValidationError):
            exam.action_conduct()

    def test_bounds_and_immutable_roster(self):
        exam, lines = self.conduct()
        for invalid in ("-1", "100.01", "nan", "inf", "1e9", "bad"):
            with self.assertRaises(ValidationError):
                lines.write({"entry": invalid})
        lines.write({"entry": "100"})
        self.assertEqual(lines[0].rate, "100.00%")
        for changes in ({"maximum": 105}, {"state": "published"}, {"result_ids": [Command.clear()]},
                        {"batch_id": self.batches[1].id}):
            with self.assertRaises(ValidationError):
                exam.write(changes)
        with self.assertRaises(ValidationError):
            exam.action_conduct()
        with self.assertRaises(ValidationError):
            lines.write({"reference": "Other"})
        with self.assertRaises(AccessError):
            lines.unlink()
        with self.assertRaises(AccessError):
            lines[0].copy()
        self.assertEqual(len(exam.result_ids), 2)

    def test_test_time_membership(self):
        self.now.return_value = self.start + timedelta(minutes=10)
        self.admissions[0]._close("completed", "Term end")
        _, first = self.conduct()
        _, second = self.conduct(start=self.now.return_value)
        self.assertEqual(first.sudo().membership_id, self.admissions.membership_ids)
        self.assertEqual(first.batch_id, self.batches[0])
        self.assertEqual(second.name, "Riya Shah")
        for when in (self.start - timedelta(seconds=1), self.start + timedelta(days=1)):
            with self.assertRaises(ValidationError):
                self.conduct(start=when)

    def test_access(self):
        exam, lines = self.conduct()
        with self.assertRaises(AccessError):
            exam.with_user(self.other).action_marks()
        with self.assertRaises(AccessError):
            lines.with_user(self.other).read(["entry"])
        with self.assertRaises(AccessError):
            lines.with_user(self.other).write({"entry": "36"})
        with self.assertRaises(AccessError):
            lines.read(["membership_id"])
        with self.assertRaises(AccessError):
            exam.result_ids.write({"entry": "36"})
        with self.assertRaises(AccessError):
            exam.with_user(self.teacher).action_review()
        with self.assertRaises(AccessError):
            lines.with_context(allowed_company_ids=self.env.company.ids).read(["name"])
        with self.assertRaises(AccessError):
            self.exams.with_user(self.teacher).create(self.schedule)

    def test_correction_and_audit(self):
        exam, lines = self.conduct()
        lines.write({"entry": "39"})
        exam.action_review()
        exam.action_publish()
        with self.assertRaises(AccessError):
            lines[0].action_correct()
        with self.assertRaises(AccessError):
            exam.result_ids[0].action_correct()
        result = lines[0].with_user(self.staff.user)
        action = result.action_correct()
        wizard = self.staff[action["res_model"]].with_context(**action["context"]).create({
            "entry": "40", "reason": " ",
        })
        with self.assertRaises(ValidationError):
            wizard.action_apply()
        wizard.reason = "Rechecked answer sheet"
        with self.assertRaises(AccessError):
            wizard.with_context(allowed_company_ids=self.env.company.ids).action_apply()
        wizard.action_apply()
        self.assertEqual(result.outcome, "pass")
        self.assertEqual(exam.state, "published")
        event = self.staff["coaching.result.event"].search([("result_id", "=", result.id)])
        self.assertTrue(event.create_date)
        self.assertEqual((event.previous, event.replacement, event.reason, event.actor_id),
                         ("39", "40", wizard.reason, self.staff.user))
        with self.assertRaises(AccessError):
            event.write({"reason": "Changed"})
        with self.assertRaises(ValidationError):
            wizard.action_apply()

    def test_report(self):
        exam, lines = self.conduct(maximum=50, threshold=20)
        lines[0].entry = "36"
        lines[1].entry = "A"
        report = self.staff["ir.actions.report"]
        name = "gt_coaching_centre.print_results"
        with self.assertRaises(ValidationError):
            report._render_qweb_html(name, lines.ids)
        exam.action_review()
        exam.action_publish()
        for user in (self.staff.user, self.teacher, self.coordinator):
            html, _ = report.with_user(user)._render_qweb_html(name, lines.ids)
            for expected in (b"Aryan Patel", b"72.00%", b"Absent"):
                self.assertIn(expected, html)
        with self.assertRaises(AccessError):
            report.with_user(self.other)._render_qweb_html(name, lines.ids)

    def test_bulk_validation_and_assigned_scope(self):
        exam, lines = self.conduct()
        _, smaller = self.conduct(maximum=25, threshold=10)
        with self.assertRaises(ValidationError):
            (lines | smaller).write({"entry": "30"})
        self.assertFalse(any((lines | smaller).mapped("entry")))
        self.assertEqual(exam.with_user(self.teacher).faculty_options, self.teachers[0])
        self.assertEqual(exam.faculty_options, self.teachers)
        other_test, _ = self.conduct(faculty_id=self.teachers[1].id)
        with self.assertRaises(AccessError):
            (lines | other_test.result_ids.with_user(self.teacher)).write({"entry": "10"})
        self.assertFalse(any(lines.mapped("entry")))

    def test_acceptance_score_limits(self):
        for limit in (0, 100):
            record = self.exams.create(dict(self.schedule, threshold=limit))
            self.assertEqual(record.threshold, limit)
        exam, lines = self.conduct(maximum=50, threshold=20)
        for invalid in ("-1", "oops", "51"):
            with self.assertRaises(ValidationError):
                lines[0].entry = invalid
        lines[0].entry = "35"
        lines[1:].write({"entry": "50"})
        self.assertEqual(lines.mapped("rate"), ["70.00%", "100.00%"])
        exam.action_review()
        exam.action_publish()
        ids = exam.result_ids.ids
        with self.assertRaises(ValidationError):
            exam.action_publish()
        self.assertEqual(exam.result_ids.ids, ids)
        line = lines[0].with_user(self.staff.user)
        action = line.action_correct()
        change = self.staff[action["res_model"]].with_context(**action["context"]).create({
            "entry": "36", "reason": " ",
        })
        with self.assertRaises(ValidationError):
            change.action_apply()
        change.reason = "Second reading"
        change.action_apply()
        self.assertEqual(line.rate, "72.00%")
        event = self.staff["coaching.result.event"].search([("result_id", "=", line.id)])
        self.assertEqual((event.previous, event.replacement, event.actor_id, event.reason),
                         ("35", "36", self.staff.user, change.reason))
        self.assertTrue(event.create_date)
        with self.assertRaises(AccessError):
            event.unlink()

    def test_acceptance_publication_progress(self):
        def progress():
            action = self.admissions[0].action_progress()
            return self.staff[action["res_model"]].browse(action["res_id"])._data()["total"]

        for i, score in enumerate(("60", "80", "10", "A")):
            exam, lines = self.conduct(start=self.start + timedelta(hours=i))
            lines.write({"entry": score})
            exam.action_review()
            if i == 1:
                self.assertEqual(progress()["average"], "60.00%")
            exam.action_publish()
            if i == 1:
                self.assertEqual(progress()["average"], "70.00%")
        exam, lines = self.conduct(start=self.start + timedelta(hours=5))
        lines.write({"entry": "100"})
        data = progress()
        self.assertEqual((data["passed"], data["failed"], data["absent"], data["average"]),
                         (2, 1, 1, "50.00%"))

    def test_acceptance_comparable_groups(self):
        student = self.staff["coaching.student"].create({"name": "Third", "phone": "777"})
        admission = self.staff["coaching.admission"].create({
            "student_id": student.id, "course_id": self.vals["course_id"],
            "batch_id": self.vals["batch_id"], "agreed_fee": 30000,
        })
        self.now.return_value = self.start + timedelta(hours=1)
        admission.action_confirm()
        self.now.return_value += timedelta(hours=2)
        record, initial = self.conduct()
        self.assertEqual(len(initial), 2)
        self.assertNotIn(admission, initial.sudo().admission_id)
        exam, lines = self.conduct(start=self.start + timedelta(hours=2))
        self.assertEqual(len(lines), 3)
        for line, score in zip(lines, ("40", "60", "80")):
            line.entry = score
        exam.action_review()
        exam.action_publish()
        action = admission.action_progress()
        data = self.staff[action["res_model"]].browse(action["res_id"])._data()
        self.assertEqual(data["batch_rate"], "60.00%")

    def test_acceptance_exam_scope(self):
        subject = self.staff["gt.coaching.subject"].create({"name": "Foreign", "code": "OUT"})
        self.batches[0].write({"faculty_ids": [Command.set(self.teachers[0].ids)]})
        for vals in ({"subject_id": subject.id}, {"faculty_id": self.teachers[1].id}):
            with self.assertRaises(ValidationError):
                self.exams.create(dict(self.schedule, **vals))
        exam, lines = self.conduct()
        self.assertEqual((exam.maximum, exam.threshold, exam.type_id, exam.start, exam.batch_id),
                         (100, 40, self.kind, self.start, self.batches[0]))
        lines.write({"entry": "64"})
        exam.action_review()
        exam.action_publish()
        action = self.admissions[0].action_progress()
        data = self.staff[action["res_model"]].browse(action["res_id"])._data()
        self.assertEqual(data["total"]["average"], "64.00%")
