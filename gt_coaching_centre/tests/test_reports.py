from datetime import datetime
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase

from . import test_fees
from .test_progress import open_progress, progress_fixture


def report_fixture(env):
    staff, aryan, other, first, third, draft, absent, subject, teachers, coordinator = progress_fixture(env)
    booking = staff["gt.coaching.booking"].search([
        ("batch_id", "=", aryan.transfer_ids.source_batch_id.id),
    ], order="start", limit=3)
    attendance = staff["coaching.attendance"].search([
        ("register_id.booking_id", "in", booking.ids), ("admission_id", "=", aryan.id),
    ])
    return staff, teachers, coordinator, {
        "admission": aryan, "student": aryan.student_id, "batch": aryan.batch_id,
        "timetable": booking, "attendance": attendance,
        "results": first.with_user(coordinator), "progress": open_progress(aryan),
        "transfers": aryan.transfer_ids,
    }


class TestReports(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff, cls.teachers, cls.coordinator, cls.docs = report_fixture(cls.env)
        cls.manager = cls.staff.user
        cls.teacher = cls.teachers[0].user_id

    def html(self, key, docs):
        return docs.env["ir.actions.report"]._render_qweb_html(
            "gt_coaching_centre.print_" + key, docs.ids
        )[0]

    def test_manager_and_coordinator(self):
        with patch.object(fields.Datetime, "now", return_value=datetime(2028, 1, 5)):
            for key, expected in {
                "student": [b"Aryan Patel", b"5550120"],
                "admission": [b"Aryan Patel", b"GPSC Evening B", b"30,000"],
                "batch": [b"GPSC Evening B", b"Aryan Patel", b"Occupied"],
                "timetable": [b"GPSC Morning A", b"Room R1", b"Mehul Shah"],
                "attendance": [b"Aryan Patel", b"92.00%"],
                "results": [b"Aryan Patel", b"64.00%"],
                "progress": [b"Aryan Patel", b"74.00%"],
                "transfers": [b"GPSC Morning A", b"GPSC Evening B"],
            }.items():
                html = self.html(key, self.docs[key])
                for text in expected:
                    self.assertIn(text, html, key)
                self.assertNotIn(b"Private Peer", html)
            old = self.html("batch", self.docs["transfers"].source_batch_id)
            self.assertIn(b"Private Peer One", old)
            self.assertNotIn(b"Aryan Patel", old)

    def test_report_restrictions(self):
        for key in ("student", "admission", "batch", "transfers", "progress"):
            with self.assertRaises(AccessError):
                self.html(key, self.docs[key].with_user(self.teacher))
        with self.assertRaises(AccessError):
            self.html("batch", self.docs["batch"].with_user(self.coordinator))
        original = self.docs["timetable"]
        self.assertIn(b"Room R1", self.html("timetable", original.with_user(self.teacher)))
        for key in ("timetable", "attendance", "results"):
            with self.assertRaises(AccessError):
                self.html(key, self.docs[key].with_user(self.teachers[1].user_id))
        for key in ("admission", "student", "batch", "timetable"):
            with self.assertRaises(AccessError):
                self.html(key, self.docs[key].with_context(allowed_company_ids=self.env.company.ids))

    def test_admission_status(self):
        with patch.object(fields.Datetime, "now", return_value=datetime(2028, 1, 5)):
            student = self.staff["coaching.student"].create({"name": "Draft only", "phone": "5559876"})
            batch = self.docs["batch"]
            draft = self.staff["coaching.admission"].create({
                "student_id": student.id, "course_id": batch.course_id.id,
                "batch_id": batch.id, "agreed_fee": 15000,
            })
            with self.assertRaises(ValidationError):
                self.html("admission", draft)
            draft.action_confirm()
            draft._close("cancelled", "Withdrawn")
            with self.assertRaises(ValidationError):
                self.html("admission", draft)

    def test_export_controls(self):
        permission = self.env.ref("base.group_allow_export")
        self.teacher.sudo().write({"group_ids": [Command.unlink(permission.id)]})
        with self.assertRaises(UserError):
            self.docs["results"].with_user(self.teacher).export_data(["entry"])
        (self.teacher | self.manager).sudo().write({"group_ids": [Command.link(permission.id)]})
        self.assertEqual(self.docs["student"].export_data(["name"])["datas"], [["Aryan Patel"]])
        with self.assertRaises(AccessError):
            self.docs["student"].with_user(self.teacher).export_data([".id"])
        with self.assertRaises(AccessError):
            self.docs["attendance"].with_user(self.teacher).export_data(["admission_id/student_id/phone"])
        with self.assertRaises(AccessError):
            self.docs["student"].with_context(allowed_company_ids=self.env.company.ids).export_data([".id"])
        hidden = self.staff["coaching.result"].search([("exam_id.faculty_id", "=", self.teachers[1].id)])
        self.assertTrue(hidden)
        with self.assertRaises(AccessError):
            hidden.with_user(self.teacher).export_data([".id"])

    def test_reporting_views_and_aggregates(self):
        for key in ("enquiries", "admissions", "occupancy", "fees", "attendance", "performance", "transfers"):
            action = self.staff["ir.actions.actions"]._for_xml_id("gt_coaching_centre.analysis_" + key)
            expected = ["list"] if key in ("fees", "occupancy") else ["list", "pivot", "graph"]
            self.assertEqual([kind for _, kind in action["views"]], expected)
            model = self.staff[action["res_model"]]
            for view_id, kind in action["views"]:
                self.assertTrue(model.get_view(view_id=view_id, view_type=kind)["arch"])
            search = self.staff.ref("gt_coaching_centre.analysis_" + key + "_search")
            self.assertTrue(model.get_view(view_id=search.id, view_type="search")["arch"])
        results = self.staff["coaching.result"]
        domain = [("exam_id.state", "=", "published"), ("outcome", "=", "pass")]
        self.assertEqual(results._read_group(domain, [], ["__count"])[0][0], 9)
        self.assertEqual(results.with_user(self.teacher)._read_group(domain, [], ["__count"])[0][0], 6)
        self.assertFalse(self.staff["coaching.admission"]._fields["agreed_fee"].aggregator)


class TestReportFees(TransactionCase):
    schedule = test_fees.TestFees.schedule
    invoice = test_fees.TestFees.invoice
    pay = test_fees.TestFees.pay

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        test_fees.TestFees.setup_fees.__func__(cls)

    def test_filtered_outstanding(self):
        plan = self.schedule()
        self.pay(self.invoice(plan.installment_ids[0]), 10000)
        self.pay(self.invoice(plan.installment_ids[1]), 4000)
        model = self.finance["coaching.installment"]
        selected = model.search([("outstanding", ">", 0), ("due_date", "<=", self.today)])
        self.assertEqual(selected, plan.installment_ids[1])
        report = self.finance["ir.actions.report"]
        name = "gt_coaching_centre.print_open_fees"
        html, _ = report._render_qweb_html(name, selected.ids)
        self.assertIn(b"INR", html)
        self.assertIn(b"6,000.00", html)
        self.assertNotIn(b"16,000.00", html)
        full, _ = report._render_qweb_html(name, plan.installment_ids.ids)
        self.assertIn(b"16,000.00", full)
        with self.assertRaises(AccessError):
            report.with_user(self.teachers[0].user_id)._render_qweb_html(name, selected.ids)
