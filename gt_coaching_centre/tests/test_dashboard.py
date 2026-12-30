import logging
from datetime import datetime
from time import perf_counter
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user

from . import test_fees
from .test_timetable import setup_academy

_logger = logging.getLogger(__name__)


def metrics(data):
    return {item["key"]: item for item in data["cards"]}


class TestDashboard(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff, cls.teachers, cls.rooms, cls.batches, _, slot = setup_academy(cls.env)
        cls.company = cls.staff.company
        cls.batch = cls.batches[0]
        cls.course = cls.batch.course_id
        cls.users = {}
        for key in ("exam", "receptionist", "counselor", "second", "staff", "admin"):
            role = "counselor" if key == "second" else key
            cls.users[key] = new_test_user(
                cls.env, login=f"dashboard_{cls.company.id}_{key}",
                groups="gt_coaching_centre." + role if role != "staff" else "base.group_user",
                context={"no_reset_password": True}, company_id=cls.company.id,
                company_ids=[Command.set(cls.company.ids)],
            )
        cls.dashboard = cls.staff["coaching.dashboard"]
        cls.session = cls.staff["gt.coaching.session"].create({
            "name": "Spring", "code": "S", "start_date": "2028-01-01", "end_date": "2028-06-30",
        })
        cls.student = cls.staff["coaching.student"].create({"name": "Aryan Patel", "phone": "5550143"})
        other = cls.course.copy({"code": "C2", "name": "Another course"})
        cls.other_batch = cls.batch.copy({"code": "B2", "course_id": other.id, "name": "Other"})
        with patch.object(fields.Datetime, "now", return_value=datetime(2028, 1, 3, 8)):
            for batch in (cls.batch, cls.other_batch):
                admission = cls.staff["coaching.admission"].create({
                    "batch_id": batch.id, "course_id": batch.course_id.id, "student_id": cls.student.id,
                    "agreed_fee": 30000,
                })
                admission.action_confirm()
            booking = cls.staff["gt.coaching.booking"].create(slot)
            action = booking.with_user(cls.teachers[0].user_id).action_attendance()
            register = cls.staff[action["res_model"]].with_user(cls.teachers[0].user_id).browse(action["res_id"])
            register.action_fill("late")
            register.action_confirm()
            cls.staff["gt.coaching.booking"].create(dict(slot, faculty_id=cls.teachers[1].id,
                                                         start="2028-01-03 10:00:00", end="2028-01-03 11:00:00"))
            for key in ("counselor", "second"):
                env = cls.dashboard.with_user(cls.users[key]).env
                lead = env["gt.coaching.enquiry"].create({
                    "name": "Enquiry " + key, "phone": "5551111", "course_id": cls.course.id,
                    "source_id": env["gt.coaching.source"].search([], limit=1).id,
                    "followup_at": "2028-01-03 09:00:00",
                })
                if key == "counselor":
                    env["gt.coaching.demo"].create({
                        "enquiry_id": lead.id, "subject_id": slot["subject_id"], "room_id": slot["room_id"],
                        "faculty_id": slot["faculty_id"], "start": "2028-01-03 16:00:00", "end": "2028-01-03 17:00:00",
                    })
            exam_env = cls.dashboard.with_user(cls.users["exam"]).env
            kind = exam_env["coaching.test.type"].create({"name": "Unit", "code": "U"})
            exam_env["coaching.exam"].create({
                "name": "Assessment", "type_id": kind.id, "course_id": cls.course.id,
                "batch_id": cls.batch.id, "subject_id": slot["subject_id"], "faculty_id": cls.teachers[0].id,
                "start": "2028-01-04 09:00:00",
            })

    def setUp(self):
        super().setUp()
        timer = patch.object(fields.Datetime, "now", return_value=datetime(2028, 1, 3, 12))
        timer.start()
        self.addCleanup(timer.stop)

    def assert_drills(self, model, data):
        for card in data["cards"] + data.get("trend", []):
            action = card["action"]
            rows = model.env[action["res_model"]].search(action["domain"])
            actual = sum(rows.mapped("available")) if card.get("key") == "seats" else len(rows)
            self.assertEqual(actual, card["value"], action["name"])
        if "attendance" in data:
            att = data["attendance"]
            self.assertEqual(model.env["coaching.attendance"].search_count(att["action"]["domain"]), att["total"])

    def test_unique_and_drills(self):
        data = self.dashboard.snapshot()
        cards = metrics(data)
        self.assertEqual(cards["students"]["value"], 1)
        self.assertEqual(cards["admissions"]["value"], 2)
        self.assertEqual(cards["seats"]["value"], 118)
        self.assertEqual(cards["classes"]["value"], 2)
        self.assertEqual(cards["tests"]["value"], 1)
        self.assertEqual(data["trend_total"], 2)
        self.assertEqual(data["attendance"]["value"], "100.00%")
        self.assert_drills(self.dashboard, data)

    def test_filters(self):
        data = self.dashboard.snapshot({"session": self.session.id, "course": self.course.id, "batch": self.batch.id})
        self.assertEqual(metrics(data)["admissions"]["value"], 1)
        self.assertEqual(metrics(data)["seats"]["value"], 39)
        self.assertNotIn("leads", metrics(data))
        self.assert_drills(self.dashboard, data)
        empty = self.dashboard.snapshot(dict(data["filters"], start="2028-02-01"))
        self.assertEqual(metrics(empty), metrics(data))
        self.assertEqual(empty["trend_total"], 0)
        self.assertEqual(empty["attendance"]["value"], "N/A")
        self.assert_drills(self.dashboard, empty)

    def test_rejected_filters(self):
        for filters in ({"company": self.env.company.id}, {"company": True}, {"session": -1},
                        {"batch": self.other_batch.id, "course": self.course.id}, {"course": -1},
                        {"start": "2028-01-05", "end": "2028-01-01"}, {"end": "invalid"},
                        {"session": self.session.id, "start": "2027-12-31"}, {"domain": []}):
            with self.assertRaises(ValidationError):
                self.dashboard.snapshot(filters)

    def test_academic_and_intake_roles(self):
        for i, teacher in enumerate(self.teachers):
            model = self.dashboard.with_user(teacher.user_id)
            data = model.snapshot()
            self.assertNotIn("finance", data)
            self.assertNotIn("trend", data)
            self.assertEqual(metrics(data)["classes"]["value"], 1)
            self.assertEqual(metrics(data)["tests"]["value"], 1 - i)
            self.assertEqual(data["attendance"]["total"], 1 - i)
            self.assert_drills(model, data)
        for key in ("exam", "receptionist"):
            model = self.dashboard.with_user(self.users[key])
            data = model.snapshot()
            self.assertNotIn("finance", data)
            self.assert_drills(model, data)
        self.assertIn("finance", self.dashboard.with_user(self.users["admin"]).snapshot())
        with self.assertRaises(AccessError):
            self.dashboard.with_user(self.users["staff"]).snapshot()

    def test_counselor_scope(self):
        for key in ("counselor", "second"):
            model = self.dashboard.with_user(self.users[key])
            data = model.snapshot()
            self.assertNotIn("finance", data)
            self.assertEqual({k: c["value"] for k, c in metrics(data).items()},
                             {"leads": 1, "due": 1, "demos": int(key == "counselor")})
            self.assert_drills(model, data)
            with self.assertRaises(ValidationError):
                model.snapshot({"batch": self.batch.id})

    def test_queue_order_and_assignment(self):
        queues = self.dashboard.with_user(self.users["counselor"]).env["gt.coaching.enquiry"]
        first = queues.search([])
        first.ensure_one()
        values = {"phone": "5550123", "course_id": self.course.id, "source_id": first.source_id.id}
        records = queues.create([
            dict(values, name="No date"),
            dict(values, name="Tie", followup_at=first.followup_at),
            dict(values, name="Early", followup_at="2028-01-03 08:00:00"),
        ])
        self.assertEqual(queues.search([]).ids, [records[2].id, records[1].id, first.id, records[0].id])
        self.assertEqual(queues.search([], limit=2).ids, [records[2].id, records[1].id])

    def test_seat_counts_at_period_boundaries(self):
        batches = self.batch | self.other_batch
        for moment, expected in [(datetime(2028, 1, 3, 7, 59, 59), 0), (datetime(2028, 1, 3, 8), 1)]:
            with patch.object(fields.Datetime, "now", return_value=moment):
                batches.invalidate_recordset(["occupied", "available"])
                self.assertEqual(batches.mapped("occupied"), [expected, expected])
                self.assertEqual(batches.mapped("available"), [b.capacity - expected for b in batches])
                self.assert_drills(self.dashboard, self.dashboard.snapshot({"batch": self.batch.id}))

    def test_measurement(self):
        self.dashboard.snapshot()
        times = []
        queries = self.env.cr.sql_log_count
        for _ in range(10):
            start = perf_counter()
            self.dashboard.snapshot()
            times.append((perf_counter() - start) * 1000)
        _logger.info("Dashboard manager warm runs=10 mean_ms=%.2f max_ms=%.2f queries_per_call=%.1f",
                     sum(times) / len(times), max(times), (self.env.cr.sql_log_count - queries) / len(times))


    def test_acceptance_intake_filters(self):
        dashboard = self.dashboard.with_user(self.users["counselor"])
        leads = dashboard.env["gt.coaching.enquiry"]
        original = leads.search([])
        values = {"name": "New enquiry", "phone": "5553333", "source_id": original.source_id.id,
                  "course_id": self.course.id}
        lost = leads.create(values)
        lost.write({"stage": "lost", "lost_reason": "Unavailable"})
        leads.create(dict(values, followup_at="2028-01-04 09:00:00"))
        dashboard.env["gt.coaching.demo"].search([]).write({"state": "cancelled", "change_reason": "Away"})
        data = dashboard.snapshot()
        self.assertEqual({k: v["value"] for k, v in metrics(data).items()}, {"leads": 2, "due": 1, "demos": 0})
        self.assert_drills(dashboard, data)


class TestDashboardFees(TransactionCase):
    schedule = test_fees.TestFees.schedule
    invoice = test_fees.TestFees.invoice
    pay = test_fees.TestFees.pay

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        test_fees.TestFees.setup_fees.__func__(cls)

    def test_fee_balances(self):
        plan = self.schedule()
        self.pay(self.invoice(plan.installment_ids[0]), 10000)
        self.pay(self.invoice(plan.installment_ids[1]), 4000)
        with self.assertRaises(AccessError):
            self.admission.with_user(self.accountant).read(["agreed_fee"])
        for env in (self.staff, self.finance):
            data = env["coaching.dashboard"].snapshot({"course": self.batch.course_id.id})
            if env == self.finance:
                self.assertFalse(data["cards"])
            self.assertEqual([item["value"] for item in data["finance"]], [14000, 16000, 6000])
            for item in data["finance"]:
                self.assertEqual(item["currency"], "INR")
                lines = env["coaching.installment"].search(item["action"]["domain"])
                self.assertEqual(sum(lines.mapped(item["key"])), item["value"])
