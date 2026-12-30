import logging
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, new_test_user

from . import test_fees
from .test_timetable import setup_academy

_logger = logging.getLogger(__name__)


class TestTransfer(TransactionCase):
    schedule = test_fees.TestFees.schedule
    invoice = test_fees.TestFees.invoice
    pay = test_fees.TestFees.pay

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        test_fees.TestFees.setup_fees.__func__(cls)
        cls.target = cls.staff["gt.coaching.batch"].search([("code", "=", "B")])
        cls.target.write({"start_date": "2020-01-01", "end_date": "2099-12-31"})
        cls.teacher = cls.teachers[0].user_id
        cls.origin = cls.admission.membership_ids
        cls.start = cls.origin.start
        cls.room = cls.staff["gt.coaching.room"].search([], limit=1)
        cls.subject = cls.batch.course_id.subject_ids
        cls.coordinator = new_test_user(
            cls.env, login=f"move_exam_{cls.company.id}", groups="gt_coaching_centre.exam",
            context={"no_reset_password": True}, company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )

    def wizard(self, destination=None):
        action = self.admission.action_transfer_dialog()
        wizard = self.staff[action["res_model"]].browse(action["res_id"])
        wizard.write({"destination_id": (destination or self.target).id, "reason": "Evening schedule"})
        return wizard

    def enroll(self, batch, count):
        students = self.staff["coaching.student"].create([
            {"name": f"Student {batch.code} {i}", "phone": f"555{batch.id}{i:03}"} for i in range(count)
        ])
        admissions = self.staff["coaching.admission"].create([
            {"batch_id": batch.id, "course_id": batch.course_id.id, "student_id": s.id, "agreed_fee": 30000}
            for s in students
        ])
        for admission in admissions:
            admission.action_confirm()
        return admissions

    def booking(self, batch, start):
        return self.staff["gt.coaching.booking"].create({
            "batch_id": batch.id, "faculty_id": self.teachers[0].id, "room_id": self.room.id,
            "course_id": batch.course_id.id, "subject_id": self.subject.id,
            "start": start, "end": start + timedelta(minutes=5),
        })

    def register(self, slot):
        action = slot.with_user(self.teacher).action_attendance()
        return self.staff[action["res_model"]].with_user(self.teacher).browse(action["res_id"])

    def snapshot(self):
        self.env.flush_all()
        self.env.invalidate_all()
        admission = self.admission
        return (admission.id, admission.batch_id.id, admission.state, admission.membership_ids.read(["batch_id", "start", "end"]),
                admission.event_ids.ids, admission.transfer_ids.ids, self.batch.occupied, self.target.occupied)

    def test_transfer_preserves_history(self):
        plan = self.schedule()
        move = self.invoice(plan.installment_ids[0])
        self.pay(move, 10000)
        self.assertEqual((plan.received, plan.outstanding), (10000, 20000))
        self.staff["gt.coaching.availability"].create({
            "faculty_id": self.teachers[0].id, "start": self.start, "end": self.start + timedelta(hours=8),
        })
        exam_env = self.staff["coaching.exam"].with_user(self.coordinator).env
        kind = exam_env["coaching.test.type"].create({"name": "Unit test", "code": "UT"})
        with patch.object(fields.Datetime, "now", return_value=self.start + timedelta(hours=5)):
            for i in range(25):
                reg = self.register(self.booking(self.batch, self.start + timedelta(minutes=10*i)))
                reg.action_fill("present" if i < 22 else "late" if i == 22 else "absent")
                reg.action_confirm()
            for i, (entry, maximum) in enumerate((("64", 100), ("36", 50), ("43", 50))):
                exam = exam_env["coaching.exam"].create({
                    "name": f"Unit {i}", "type_id": kind.id, "start": self.start + timedelta(hours=i),
                    "batch_id": self.batch.id, "faculty_id": self.teachers[0].id,
                    "course_id": self.batch.course_id.id, "subject_id": self.subject.id,
                    "maximum": maximum, "threshold": 20,
                })
                exam.action_conduct()
                exam.result_ids.with_user(self.teacher).write({"entry": entry})
                exam.action_review()
                exam.action_publish()
            self.enroll(self.batch, 31)
            self.enroll(self.target, 28)

        def linked_records():
            self.env.flush_all()
            self.env.invalidate_all()
            domain = [("admission_id", "=", self.admission.id)]
            attendance = self.staff["coaching.attendance"].search(domain, order="id")
            results = self.staff["coaching.result"].search(domain, order="id")
            current_plan = self.plans.search(domain).with_user(self.accountant)
            parts = current_plan.installment_ids
            invoice = parts.move_id
            payment = invoice._get_reconciled_invoices_partials()[0][0][2].move_id.origin_payment_id
            self.assertEqual(len(attendance), 25)
            self.assertEqual(attendance[0].rate, "92.00%")
            self.assertEqual(results.mapped("entry"), ["64", "36", "43"])
            self.assertEqual(results.mapped("maximum"), [100, 50, 50])
            self.assertEqual(results.exam_id.mapped("state"), ["published"] * 3)
            for rows in (attendance, results):
                self.assertEqual(rows.batch_id, self.batch)
                self.assertEqual(rows.membership_id, self.origin)
            self.assertEqual((current_plan.received, current_plan.outstanding), (10000, 20000))
            self.assertTrue(payment)
            return [
                self.admission.student_id.read(["name", "phone", "partner_id"]),
                self.admission.read(["name", "course_id", "student_id", "agreed_fee", "confirmed_at", "state"]),
                current_plan.read(["net", "received", "outstanding", "approved_at"]),
                parts.read(["number", "due_date", "amount", "move_id", "outstanding"]),
                invoice.read(["name", "state", "amount_total", "amount_residual", "payment_state"]),
                payment.read(["state", "amount", "move_id"]),
                attendance.read(["membership_id", "batch_id", "register_id", "mark", "start"]),
                results.read(["membership_id", "batch_id", "exam_id", "entry", "maximum", "percentage", "outcome"]),
            ]

        with patch.object(fields.Datetime, "now", return_value=self.start + timedelta(hours=6)) as clock:
            self.assertEqual((self.batch.occupied, self.target.occupied), (32, 28))
            before = linked_records()
            action = self.admission.action_transfer_dialog()
            wizard = self.staff[action["res_model"]].browse(action["res_id"])
            with Form(wizard) as form:
                form.destination_id = self.target
                form.reason = "Evening schedule"
            wizard.action_apply()
            self.assertEqual(before, linked_records())
            self.assertEqual((self.batch.occupied, self.target.occupied), (31, 29))
            self.assertEqual((self.batch.available, self.target.available), (9, 11))
            self.assertEqual(self.admission.batch_id, self.target)
            transfer = self.admission.transfer_ids
            self.assertEqual((transfer.previous_id, transfer.current_id.start, self.origin.end),
                             (self.origin, clock.return_value, clock.return_value))
            self.assertFalse(transfer.current_id.end)
            self.assertTrue(transfer.create_date)
            self.assertEqual(transfer.actor_id, self.staff.user)
            self.assertEqual(transfer.reason, "Evening schedule")
            self.assertEqual(len(self.admission.membership_ids), 2)
            new = self.register(self.booking(self.target, clock.return_value))
            self.assertEqual(len(new.line_ids), 29)
            self.assertIn(transfer.current_id, new.sudo().line_ids.membership_id)
            clock.return_value += timedelta(minutes=10)
            old = self.register(self.booking(self.batch, clock.return_value))
            self.assertEqual(len(old.line_ids), 31)
            self.assertNotIn(self.admission, old.sudo().line_ids.admission_id)
            _logger.info("Transfer verified: 32/40 to 31/40 and 28/40 to 29/40. Unchanged IDs %s. "
                         "INR 10000 received, 20000 due. 25 attendance lines, scores 64/100, 36/50, 43/50.",
                         [[row["id"] for row in group] for group in before])

    def test_duplicate_and_stale(self):
        first, stale = self.wizard(), self.wizard()
        first.action_apply()
        before = self.snapshot()
        for wizard in (first, stale):
            with self.assertRaises(ValidationError):
                wizard.action_apply()
            self.assertEqual(before, self.snapshot())
        self.wizard(self.batch).action_apply()
        with self.assertRaises(ValidationError):
            stale.action_apply()
        self.assertEqual(len(self.admission.transfer_ids), 2)

    def test_rollback_after_history(self):
        wizard = self.wizard()
        before = self.snapshot()
        with patch.object(type(self.admission), "_event", side_effect=ValidationError("Audit failure")):
            with self.assertRaisesRegex(ValidationError, "Audit failure"):
                wizard.action_apply()
        self.assertEqual(before, self.snapshot())
        wizard.action_apply()
        self.assertEqual(self.target.occupied, 1)

    def test_invalid_destination(self):
        wizard = self.wizard(self.batch)
        with self.assertRaises(ValidationError):
            wizard.action_apply()
        course = self.batch.course_id.copy({"code": "JEE", "name": "JEE"})
        other = self.target.copy({"code": "C", "course_id": course.id})
        wizard.destination_id = other
        with self.assertRaises(ValidationError):
            wizard.action_apply()
        self.target.active = False
        wizard.destination_id = self.target
        with self.assertRaises(ValidationError):
            wizard.action_apply()
        self.assertFalse(self.origin.end)

    def test_last_seat_taken(self):
        self.target.capacity = 1
        wizard = self.wizard()
        self.enroll(self.target, 1)
        before = self.snapshot()
        with self.assertRaisesRegex(ValidationError, "No seats"):
            wizard.action_apply()
        self.assertEqual(before, self.snapshot())

    def test_time_and_reason(self):
        now = fields.Datetime.now()
        with patch.object(fields.Datetime, "now", return_value=now) as clock:
            wizard = self.wizard()
            for offset in (-1, 1):
                wizard.effective_at = now + timedelta(seconds=offset)
                with self.assertRaises(ValidationError):
                    wizard.action_apply()
            wizard.write({"effective_at": now, "reason": " "})
            with self.assertRaises(ValidationError):
                wizard.action_apply()
            clock.return_value += timedelta(seconds=45)
            wizard.reason = "Updated shift"
            wizard.action_apply()
            self.assertEqual(self.origin.end, now)

    def test_frozen_boundary(self):
        now = self.start + timedelta(minutes=5)
        self.staff["gt.coaching.availability"].create({
            "faculty_id": self.teachers[0].id, "start": now, "end": now + timedelta(hours=1),
        })
        with patch.object(fields.Datetime, "now", return_value=now) as clock:
            wizard = self.wizard()
            self.register(self.booking(self.batch, now))
            clock.return_value += timedelta(seconds=10)
            wizard.effective_at = now
            with self.assertRaises(ValidationError):
                wizard.action_apply()
            wizard.effective_at = False
            wizard.action_apply()
            self.assertEqual(self.origin.end, clock.return_value)

    def test_access_and_report(self):
        wizard = self.wizard()
        with self.assertRaises(AccessError):
            self.admission.with_user(self.teacher).action_transfer_dialog()
        with self.assertRaises(AccessError):
            wizard.with_user(self.teacher).action_apply()
        with self.assertRaises(ValidationError):
            self.admission.batch_id = self.target
        wizard.action_apply()
        history = self.admission.transfer_ids
        with self.assertRaises(AccessError):
            history.write({"reason": "Changed"})
        with self.assertRaises(AccessError):
            history.unlink()
        with self.assertRaises(AccessError):
            history.with_context(allowed_company_ids=self.env.company.ids).read(["reason"])
        report = self.staff["ir.actions.report"]
        html, _ = report._render_qweb_html("gt_coaching_centre.print_transfers", history.ids)
        for text in ("Aryan Patel", "GPSC Morning A", "GPSC Evening B", "Evening schedule"):
            self.assertIn(text.encode(), html)
        with self.assertRaises(AccessError):
            report.with_user(self.teacher)._render_qweb_html("gt_coaching_centre.print_transfers", history.ids)

    def test_closed_admission(self):
        wizard = self.wizard()
        self.admission._close("completed", "Term end")
        with self.assertRaises(ValidationError):
            wizard.action_apply()
        with self.assertRaises(ValidationError):
            self.admission.action_transfer_dialog()

    def test_company_boundary(self):
        _, _, _, batches, _, _ = setup_academy(self.env)
        wizard = self.wizard()
        foreign = batches[0]
        self.assertNotIn(foreign, wizard.candidates)
        with self.assertRaises(AccessError):
            wizard.destination_id = foreign
            wizard.action_apply()
        self.assertFalse(self.origin.end)

    def test_exam_boundary(self):
        now = self.start + timedelta(minutes=5)
        exam_env = self.staff["coaching.exam"].with_user(self.coordinator).env
        kind = exam_env["coaching.test.type"].create({"name": "Quiz", "code": "Q"})
        with patch.object(fields.Datetime, "now", return_value=now):
            exam = exam_env["coaching.exam"].create({
                "name": "Boundary", "type_id": kind.id, "start": now,
                "batch_id": self.batch.id, "faculty_id": self.teachers[0].id,
                "course_id": self.batch.course_id.id, "subject_id": self.subject.id,
            })
            exam.action_conduct()
            wizard = self.wizard()
            with self.assertRaisesRegex(ValidationError, "frozen"):
                wizard.action_apply()
        self.assertFalse(self.origin.end)

    def test_seat_released_during_wizard(self):
        self.target.capacity = 1
        occupant = self.enroll(self.target, 1)
        now = fields.Datetime.now()
        with patch.object(fields.Datetime, "now", return_value=now) as clock:
            wizard = self.wizard()
            wizard.effective_at = now
            clock.return_value += timedelta(seconds=20)
            occupant._close("completed", "Completed course")
            with self.assertRaisesRegex(ValidationError, "Seats changed"):
                wizard.action_apply()
            wizard.effective_at = False
            wizard.action_apply()
            self.assertEqual(self.origin.end, clock.return_value)

    def test_acceptance_partial_and_third_batch(self):
        plan = self.schedule()
        first, second, third = plan.installment_ids
        self.pay(self.invoice(first), 10000)
        self.pay(self.invoice(second), 4000)

        def snapshot():
            self.env.invalidate_all()
            moves = plan.installment_ids.move_id
            return (plan.id, plan.partner_id.id, plan.installment_ids.ids,
                    plan.installment_ids.mapped("due_date"), moves.ids,
                    moves.line_ids.matched_credit_ids.ids, plan.received, plan.outstanding)

        before = snapshot()
        self.assertEqual(before[-2:], (14000, 16000))
        self.assertTrue(before[5])
        later = self.batch.copy({"code": "C", "name": "Third batch",
                                 "faculty_ids": [Command.set(self.teachers.ids)]})
        with patch.object(fields.Datetime, "now", return_value=self.start + timedelta(minutes=5)) as clock:
            self.wizard().action_apply()
            self.assertEqual(snapshot(), before)
            clock.return_value += timedelta(minutes=10)
            self.wizard(later).action_apply()
            periods = self.admission.membership_ids.sorted("start")
            self.assertEqual(periods.mapped("batch_id").ids, [self.batch.id, self.target.id, later.id])
            self.assertEqual(periods.mapped("end"), [periods[1].start, periods[2].start, False])
            self.assertEqual(len(self.admission.transfer_ids), 2)
            self.assertEqual(snapshot(), before)
            self.assertFalse(third.move_id)
