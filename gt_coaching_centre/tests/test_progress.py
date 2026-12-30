from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, new_test_user

from .test_timetable import setup_academy


def open_progress(source):
    action = source.action_progress()
    return source.env[action["res_model"]].browse(action["res_id"])


def progress_fixture(env):
    staff, teachers, _, batches, _, slot = setup_academy(env)
    coordinator = new_test_user(
        env, login=f"progress_exam_{staff.company.id}", groups="gt_coaching_centre.exam",
        context={"no_reset_password": True}, company_id=staff.company.id, company_ids=[Command.set(staff.company.ids)],
    )
    exam_env = staff["coaching.exam"].with_user(coordinator).env
    kind = exam_env["coaching.test.type"].create({"name": "Monthly", "code": "MT"})
    students = staff["coaching.student"].create([
        {"name": name, "phone": str(5550120 + i)}
        for i, name in enumerate(("Aryan Patel", "Private Peer One", "Private Peer Two"))
    ])
    course = batches[0].course_id
    extra = staff["gt.coaching.subject"].create({"name": "Economics", "code": "EC"})
    teachers.write({"subject_ids": [Command.link(extra.id)]})
    course.write({"subject_ids": [Command.link(extra.id)]})
    different = course.copy({"name": "Other course", "code": "OTHER"})
    other = batches[0].copy({"course_id": different.id, "name": "Excluded batch", "code": "OTHER"})
    start = datetime(2028, 1, 3, 8)
    with patch.object(fields.Datetime, "now", return_value=start) as clock:
        admissions = staff["coaching.admission"].create([
            {"student_id": s.id, "course_id": course.id, "batch_id": batches[0].id, "agreed_fee": 30000}
            for s in students
        ])
        for record in admissions:
            record.action_confirm()
        aryan = admissions[0]
        second = staff["coaching.admission"].create({
            "student_id": students[0].id, "course_id": different.id, "batch_id": other.id, "agreed_fee": 30000,
        })
        second.action_confirm()
        clock.return_value = start + timedelta(hours=7)
        for i in range(27):
            when = start + timedelta(minutes=i * 10)
            values = dict(slot, start=when, end=when + timedelta(minutes=10))
            if i == 26:
                values.update(batch_id=other.id, course_id=different.id)
            booking = staff["gt.coaching.booking"].create(values)
            action = booking.with_user(teachers[0].user_id).action_attendance()
            register = staff[action["res_model"]].with_user(teachers[0].user_id).browse(action["res_id"])
            register.action_fill("present" if i < 22 else "late" if i == 22 else "absent")
            if i != 25:
                register.action_confirm()

        def exam(index, score, maximum, batch=batches[0], teacher=teachers[0], subject=slot["subject_id"],
                 publish=True):
            record = exam_env["coaching.exam"].create({
                "name": f"Unit {index}", "type_id": kind.id, "batch_id": batch.id,
                "faculty_id": teacher.id, "course_id": batch.course_id.id, "subject_id": subject,
                "start": start + timedelta(hours=index), "maximum": maximum, "threshold": 20,
            })
            record.action_conduct()
            lines = record.result_ids.with_user(teacher.user_id)
            lines.write({"entry": "20"})
            lines.filtered(lambda line: line.reference in (aryan.name, second.name)).entry = score
            if publish:
                record.action_review()
                record.action_publish()
            return lines.filtered(lambda line: line.reference == aryan.name)

        first = exam(1, "64", 100)
        exam(2, "36", 50)
        third = exam(3, "43", 50, teacher=teachers[1], subject=extra.id)
        unpublished = exam(4, "0", 100, publish=False)
        exam(5, "1", 100, batch=other)
        action = aryan.action_transfer_dialog()
        transfer = staff[action["res_model"]].browse(action["res_id"])
        transfer.write({"destination_id": batches[1].id, "reason": "Evening schedule"})
        transfer.action_apply()
        clock.return_value += timedelta(days=1)
        missing = exam(24, "A", 50, batch=batches[1])
        note = open_progress(first)
        note.remark = "Good progress with weekly revision."
        note.action_remark()
    return staff, aryan, second, first, third, unpublished, missing, extra, teachers, coordinator


class TestProgress(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        (cls.staff, cls.aryan, cls.second, cls.first, cls.third, cls.unpublished,
         cls.absent, cls.extra, cls.teachers, cls.coordinator) = progress_fixture(cls.env)

    def test_transferred_progress(self):
        data = open_progress(self.aryan)._data()
        self.assertEqual(self.aryan.batch_id.name, "GPSC Evening B")
        self.assertEqual(data["total"], {
            "attended": 23, "counted": 25, "class_absent": 2, "attendance": "92.00%", "excused": 0,
            "average": "74.00%", "passed": 3, "failed": 0, "absent": 1,
        })
        self.assertEqual([r["batch"] for r in data["trend"]], ["GPSC Morning A"] * 3 + ["GPSC Evening B"])
        self.assertEqual([r["change"] for r in data["trend"]], ["N/A", "+8.00", "+14.00", "N/A"])
        self.assertEqual(data["batches"][0]["name"], "GPSC Morning A")
        self.assertEqual(data["batch_rate"], "46.89%")
        self.assertEqual(data["trend"][0]["batch_rate"], "34.67%")
        self.assertEqual(len(data["subjects"]), 2)

    def test_filters_and_empty_range(self):
        wizard = open_progress(self.aryan)
        with Form(wizard) as form:
            form.subject_id = self.extra
            form.date_from = "2028-01-03"
            form.date_to = "2028-01-03"
        self.assertEqual(wizard.action_refresh()["res_id"], wizard.id)
        self.assertIn("86.00%", wizard.preview)
        self.assertNotIn("General Knowledge", wizard.preview)
        data = wizard._data()
        self.assertEqual(data["total"]["average"], "86.00%")
        self.assertEqual(data["total"]["attendance"], "N/A")
        self.assertFalse(data["remarks"])
        wizard.write({"subject_id": False, "date_from": "2028-01-04", "date_to": "2028-01-04"})
        self.assertEqual(wizard._data()["total"]["absent"], 1)
        self.assertEqual(wizard._data()["total"]["average"], "N/A")
        wizard.write({"date_from": "2028-01-05", "date_to": False})
        self.assertFalse(wizard._data()["trend"])
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            wizard.date_to = "2028-01-01"

    def test_other_course_and_small_batch(self):
        data = open_progress(self.second)._data()
        self.assertEqual(data["batch_rate"], "N/A")
        self.assertEqual(data["total"]["average"], "1.00%")
        self.assertEqual(data["total"]["failed"], 1)
        self.assertEqual(data["total"]["attendance"], "0.00%")
        self.assertFalse(data["remarks"])

    def test_faculty_scope(self):
        data = open_progress(self.first)._data()
        self.assertEqual(data["total"]["average"], "68.00%")
        self.assertEqual(data["total"]["attendance"], "92.00%")
        self.assertEqual(len(data["remarks"]), 1)
        other = open_progress(self.third)._data()
        self.assertEqual(other["total"]["average"], "86.00%")
        self.assertEqual(other["total"]["attendance"], "N/A")
        self.assertFalse(other["remarks"])
        with self.assertRaises(AccessError):
            open_progress(self.first.with_user(self.teachers[1].user_id))
        with self.assertRaises(AccessError):
            open_progress(self.aryan.with_user(self.teachers[0].user_id))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            open_progress(self.unpublished)

    def test_remarks_and_escaping(self):
        line = self.staff["coaching.attendance"].search([
            ("admission_id", "=", self.aryan.id), ("register_id.state", "=", "confirmed"),
        ], limit=1)
        wizard = open_progress(line.with_user(self.teachers[0].user_id))
        wizard.remark = "  "
        with self.assertRaises(ValidationError):
            wizard.action_remark()
        wizard.remark = "Review <chapter> & revise"
        wizard.action_remark()
        manager = open_progress(self.aryan)
        self.assertEqual(len(manager._data()["remarks"]), 2)
        self.assertIn("&lt;chapter&gt;", manager.preview)
        with self.assertRaises(AccessError):
            manager.action_remark()
        with self.assertRaises(AccessError):
            self.staff["coaching.progress.remark"].search([]).unlink()

    def test_report_security(self):
        wizard = open_progress(self.aryan)
        report = self.staff["ir.actions.report"]
        name = "gt_coaching_centre.print_progress"
        self.assertEqual(wizard.action_print()["type"], "ir.actions.report")
        html, _ = report._render_qweb_html(name, wizard.ids)
        for expected in (b"Aryan Patel", b"74.00%", b"92.00%", b"GPSC Morning A", b"Good progress"):
            self.assertIn(expected, html)
        for hidden in (b"Private Peer", b"Excluded batch", b"Unit 4", b"Unit 5", b"5550120"):
            self.assertNotIn(hidden, html)
        with self.assertRaises(AccessError):
            report.with_user(self.teachers[0].user_id)._render_qweb_html(name, wizard.ids)
        with self.assertRaises(AccessError):
            open_progress(self.first.with_user(self.coordinator))
        with self.assertRaises(AccessError):
            wizard.with_context(allowed_company_ids=self.env.company.ids)._data()
        with self.assertRaises(ValidationError):
            wizard.admission_id = self.second

    def test_combined_exam_and_faculty_roles(self):
        teacher = self.teachers[0].user_id
        teacher.sudo().write({"group_ids": [Command.link(self.env.ref("gt_coaching_centre.exam").id)]})
        self.assertEqual(open_progress(self.first)._data()["total"]["average"], "68.00%")
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            open_progress(self.third.with_user(teacher))

    def test_company_date_boundaries(self):
        self.staff.company.sudo().partner_id.tz = "America/Los_Angeles"
        wizard = open_progress(self.aryan)
        wizard.write({"date_from": "2028-01-03", "date_to": "2028-01-03"})
        data = wizard._data()
        self.assertEqual(data["total"]["counted"], 25)
        self.assertEqual(data["total"]["absent"], 0)
        self.assertEqual(data["total"]["average"], "74.00%")
        self.assertEqual(data["timezone"], "America/Los_Angeles")

    def test_acceptance_aggregate_history(self):
        for model, domain in [
            ("coaching.attendance", [("register_id.state", "=", "confirmed")]),
            ("coaching.result", [("exam_id.state", "=", "published")]),
        ]:
            rows = self.staff[model].search(domain)
            self.assertTrue(rows)
            groups = self.staff[model]._read_group(domain, ["batch_id"], ["__count"])
            self.assertEqual(sum(n for batch, n in groups), len(rows))
            for batch, count in groups:
                self.assertEqual(count, len(rows.filtered(lambda row: row.batch_id == batch)))
        self.assertEqual(self.staff["coaching.transfer"].search_count([]), 1)
        wizard = open_progress(self.aryan)
        wizard.write({"date_from": "2028-01-03", "date_to": "2028-01-04"})
        self.assertEqual(len(wizard._data()["trend"]), 4)
        wizard.subject_id = self.extra
        self.assertEqual(len(wizard._data()["trend"]), 1)
        wizard.subject_id = False
        self.assertEqual(len(wizard._data()["trend"]), 4)
