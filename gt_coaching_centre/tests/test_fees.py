from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user

from .test_timetable import setup_academy


class TestFees(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_fees()

    @classmethod
    def setup_fees(cls):
        cls.staff, cls.teachers, _, batches, _, _ = setup_academy(cls.env)
        cls.company = cls.staff.company.sudo()
        cls.company.currency_id = cls.env.ref("base.INR")
        setup = cls.env["account.move"].with_company(cls.company).env
        setup["account.chart.template"].try_loading("generic_coa", cls.company)
        cls.company.currency_id = cls.env.ref("base.INR")
        cls.bank = setup["account.journal"].search([
            ("company_id", "=", cls.company.id), ("type", "=", "bank"),
        ], limit=1)
        cls.method = cls.bank.inbound_payment_method_line_ids[0]
        cls.method.payment_account_id = setup["account.account"].create({
            "name": "Test outstanding receipts", "code": "199988", "account_type": "asset_current",
            "reconcile": True, "company_ids": [Command.set(cls.company.ids)],
        })
        cls.outbound = cls.bank.outbound_payment_method_line_ids[0]
        cls.outbound.payment_account_id = cls.method.payment_account_id
        cls.income = setup["account.account"].search([
            ("company_ids", "in", cls.company.ids), ("account_type", "=", "income"),
        ], limit=1)
        cls.product = setup["product.product"].create({
            "name": "Tuition service", "type": "service", "company_id": cls.company.id,
            "taxes_id": [Command.clear()],
        })
        cls.payer = setup["res.partner"].create({"name": "Patel family", "company_id": cls.company.id})
        cls.accountant = new_test_user(
            cls.env, login=f"fees_{cls.company.id}", groups="gt_coaching_centre.finance,account.group_account_invoice",
            context={"no_reset_password": True}, company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        cls.finance = cls.staff["coaching.installment"].with_user(cls.accountant).env
        cls.structure = cls.finance["coaching.fee.structure"].create({
            "name": "Standard INR", "product_id": cls.product.id, "account_id": cls.income.id, "tax_policy": "none",
        })
        cls.student = cls.staff["coaching.student"].create({
            "name": "Aryan Patel", "phone": "555-0180", "partner_id": cls.payer.id,
        })
        cls.batch = batches[0]
        cls.batch.write({"start_date": "2020-01-01", "end_date": "2099-12-31"})
        cls.admission = cls.staff["coaching.admission"].create({
            "student_id": cls.student.id, "course_id": cls.batch.course_id.id,
            "batch_id": cls.batch.id, "agreed_fee": 30000,
        })
        cls.admission.action_confirm()
        cls.today = fields.Date.today()
        cls.values = {"admission_id": cls.admission.id, "partner_id": cls.payer.id,
                      "course_fee": 28000, "admission_fee": 2000, "count": 3,
                      "first_due": cls.today - timedelta(days=35), "structure_id": cls.structure.id}
        cls.plans = cls.staff["coaching.fee.plan"]

    def schedule(self, **kwargs):
        plan = self.plans.create(dict(self.values, **kwargs))
        plan.action_approve()
        plan = plan.with_user(self.accountant)
        plan.action_schedule()
        plan.action_schedule()
        self.assertEqual(len(plan.installment_ids), 3)
        return plan

    def invoice(self, part):
        action = part.action_invoice()
        self.assertEqual(part.action_invoice()["res_id"], action["res_id"])
        move = part.move_id
        self.assertEqual(move.invoice_date_due, part.due_date)
        move.action_post()
        self.assertEqual(move.state, "posted")
        return move

    def pay(self, move, amount):
        payment = self.finance["account.payment.register"].with_context(
            active_model="account.move", active_ids=move.ids,
        ).create({
            "journal_id": self.bank.id, "payment_method_line_id": (self.outbound if move.move_type == "out_refund" else self.method).id,
            "payment_date": self.today, "amount": amount,
        })._create_payments()
        self.assertTrue(payment.move_id)
        self.env.flush_all()

    def test_partial_payments_and_unbilled(self):
        plan = self.schedule()
        self.assertEqual(plan.currency_id.name, "INR")
        first, second, third = plan.installment_ids
        self.assertEqual(plan.installment_ids.mapped("amount"), [10000, 10000, 10000])
        self.assertEqual(plan.outstanding, 30000)
        move = self.invoice(first)
        self.assertFalse(move.amount_tax)
        self.pay(move, 10000)
        self.assertEqual((plan.received, plan.outstanding, plan.unbilled), (10000, 20000, 20000))
        self.pay(self.invoice(second), 4000)
        self.assertEqual((plan.received, plan.outstanding, plan.unbilled), (14000, 16000, 10000))
        self.assertFalse(third.move_id)
        self.assertEqual(plan.overdue, 6000)
        self.assertEqual(self.finance["coaching.installment"].search([("overdue", ">", 0)]), second)
        self.assertEqual(self.finance["coaching.installment"].search([
            ("outstanding", ">", 0), ("due_date", ">=", self.today)]), third)
        self.assertEqual(plan.with_user(self.staff.user).outstanding, 16000)

    def test_discount_and_rounding(self):
        plan = self.plans.create(dict(self.values, discount=20000))
        self.assertEqual(plan.net, 30000)
        with self.assertRaises(AccessError):
            plan.with_user(self.accountant).action_approve()
        with self.assertRaises(ValidationError):
            plan.with_user(self.accountant).action_schedule()
        plan.discount_reason = "Merit scholarship"
        plan.action_approve()
        self.assertEqual(plan.net, 10000)
        plan.with_user(self.accountant).action_schedule()
        self.assertEqual(plan.installment_ids.mapped("amount"), [3333.33, 3333.33, 3333.34])
        with self.assertRaises(ValidationError):
            plan.discount = 123
        with self.assertRaises(AccessError):
            plan.installment_ids[0].amount = 1

    def test_invalid_terms_and_access(self):
        for change in ({"discount": -1}, {"course_fee": 0}, {"count": 0}, {"discount": 30000},
                       {"approved_by": self.staff.uid}, {"admission_fee": -0.001}):
            with self.assertRaises(ValidationError):
                self.plans.create(dict(self.values, **change))
        with self.assertRaises(AccessError):
            self.finance["coaching.fee.plan"].create(self.values)
        plan = self.schedule()
        with self.assertRaises(AccessError):
            plan.with_user(self.teachers[0].user_id).read(["outstanding"])
        with self.assertRaises(AccessError):
            plan.with_user(self.staff.user).action_schedule()
        with self.assertRaises(AccessError):
            plan.with_context(allowed_company_ids=self.env.company.ids).read(["net"])
        with self.assertRaises(ValidationError):
            self.structure.write({"name": "Changed"})

    def test_cancel_preserves_posted_finance(self):
        plan = self.schedule()
        first, second, _ = plan.installment_ids
        move = self.invoice(first)
        self.pay(move, 4000)
        before = move.id, move.amount_residual, move.line_ids.ids, plan.received
        self.admission._close("cancelled", "Leaving course")
        self.assertEqual(before, (first.move_id.id, move.amount_residual, move.line_ids.ids, plan.received))
        self.assertEqual(move.state, "posted")
        self.assertEqual(self.batch.available, 40)
        with self.assertRaises(ValidationError):
            second.action_invoice()
        with self.assertRaises(UserError):
            move.button_draft()

    def test_credit_separate_from_cash(self):
        plan = self.schedule()
        move = self.invoice(plan.installment_ids[0])
        credit = move._reverse_moves([{"date": self.today, "invoice_date": self.today}], cancel=True)
        self.assertEqual(credit.move_type, "out_refund")
        self.assertEqual((plan.received, plan.credits, plan.outstanding), (0, 10000, 20000))

    def test_reports(self):
        plan = self.schedule()
        for name, docs in (("print_fee_statement", plan), ("print_open_fees", plan.installment_ids[:2])):
            report = self.finance["ir.actions.report"]
            html, _ = report._render_qweb_html("gt_coaching_centre." + name, docs.ids)
            self.assertIn(b"Aryan Patel", html)
            self.assertIn(b"INR", html)
            with self.assertRaises(AccessError):
                report.with_user(self.teachers[0].user_id)._render_qweb_html("gt_coaching_centre." + name, docs.ids)

    def test_draft_change_rejected_at_post(self):
        part = self.schedule().installment_ids[0]
        part.action_invoice()
        part.move_id.invoice_line_ids.price_unit = 9999
        with self.assertRaises(ValidationError):
            part.move_id.action_post()
        self.assertEqual(part.move_id.state, "draft")
        self.assertEqual(part.unbilled, 10000)

    def test_included_tax(self):
        tax = self.env["account.tax"].with_company(self.company).create({
            "name": "Test 10 percent included", "amount": 10, "amount_type": "percent",
            "type_tax_use": "sale", "price_include_override": "tax_included",
            "company_id": self.company.id,
        })
        self.structure.write({"tax_policy": "included", "tax_id": tax.id})
        part = self.schedule().installment_ids[0]
        move = self.invoice(part)
        self.assertEqual(move.amount_total, 10000)
        self.assertEqual(move.amount_tax, 909.09)
        self.assertEqual(part.outstanding, 10000)

    def test_outbound_refund(self):
        plan = self.schedule()
        move = self.invoice(plan.installment_ids[0])
        self.pay(move, 10000)
        credit = move._reverse_moves([{"date": self.today, "invoice_date": self.today}])
        credit.action_post()
        self.pay(credit, 10000)
        self.assertEqual((plan.received, plan.refunded, plan.credits), (10000, 10000, 0))
        self.assertEqual(plan.outstanding, 20000)
        with self.assertRaises(ValidationError):
            move.invoice_line_ids.write({"price_unit": 1})

    def test_remove_reconciliation(self):
        plan = self.schedule()
        move = self.invoice(plan.installment_ids[0])
        self.pay(move, 4000)
        self.assertEqual(plan.received, 4000)
        move.sudo().line_ids.filtered(lambda l: l.account_type == "asset_receivable").remove_move_reconcile()
        self.assertEqual((plan.received, plan.outstanding), (0, 30000))

    def test_acceptance_billing(self):
        from psycopg2.errors import UniqueViolation
        from odoo.tools import mute_logger

        with self.assertRaises(ValidationError):
            self.plans.create(dict(self.values, discount=30001))
        plan = self.schedule(first_due=self.today.replace(month=1, day=1))
        self.assertEqual(plan.gross, 30000)
        with self.assertRaises((ValidationError, UniqueViolation)), mute_logger("odoo.sql_db"):
            self.plans.create(self.values)
        original = plan.installment_ids.ids
        plan.action_schedule()
        self.assertEqual(plan.installment_ids.ids, original)
        self.assertEqual(plan.installment_ids.mapped("due_date"),
                         [self.today.replace(month=i, day=1) for i in (1, 2, 3)])
        first = plan.installment_ids[0]
        move = self.invoice(first)
        self.assertEqual((move.partner_id, move.amount_total, move.currency_id, move.amount_tax),
                         (self.payer, 10000, self.company.currency_id, 0))
        self.assertEqual(move.invoice_line_ids.product_id, self.product)
        self.assertEqual(move.invoice_line_ids.account_id, self.income)
        with self.assertRaises((AccessError, ValidationError)):
            plan.with_user(self.staff.user).write({"received": 999})
        self.assertFalse(plan.received)

    def test_acceptance_discount(self):
        user = new_test_user(self.env, login=f"desk_{self.company.id}", groups="gt_coaching_centre.receptionist",
                             context={"no_reset_password": True}, company_id=self.company.id,
                             company_ids=[Command.set(self.company.ids)])
        plan = self.plans.create(dict(self.values, discount=3000))
        with self.assertRaises(ValidationError):
            plan.action_approve()
        plan.discount_reason = "Scholarship"
        for actor in (user, self.accountant):
            with self.assertRaises(AccessError):
                plan.with_user(actor).action_approve()
        plan.action_approve()
        self.assertEqual((plan.net, plan.approved_by, plan.discount_reason),
                         (27000, self.staff.user, "Scholarship"))
        self.assertTrue(plan.approved_at)

    def test_acceptance_due_today(self):
        plan = self.schedule(first_due=self.today)
        self.assertEqual(plan.installment_ids[0].due_date, self.today)
        self.assertEqual((plan.overdue, plan.outstanding), (0, 30000))

    def test_acceptance_plan_scope(self):
        plan = self.schedule()
        course = self.batch.course_id.copy({"code": "C2", "name": "Second"})
        batch = self.batch.copy({"course_id": course.id, "code": "C2", "name": "Other"})
        second = self.staff["coaching.admission"].create({
            "student_id": self.student.id, "batch_id": batch.id, "course_id": course.id,
            "agreed_fee": 30000,
        })
        second.action_confirm()
        other = self.schedule(admission_id=second.id)
        self.assertNotEqual(plan, other)
        self.assertFalse(plan.installment_ids & other.installment_ids)
        self.assertEqual((plan.outstanding, other.outstanding), (30000, 30000))
