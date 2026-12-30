from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user

from . import test_fees


class TestIntegrity(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        test_fees.TestFees.setup_fees.__func__(cls)
        cls.roles = {"manager": cls.staff.user, "faculty": cls.teachers[0].user_id}
        for key in ("admin", "receptionist", "finance", "exam", "counselor", "native"):
            group = "account.group_account_invoice" if key == "native" else "gt_coaching_centre." + key
            cls.roles[key] = new_test_user(
                cls.env, login="integrity_" + key, groups=group, context={"no_reset_password": True},
                company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
            )
        cls.env["res.users"].browse([u.id for u in cls.roles.values()]).write({
            "group_ids": [Command.link(cls.env.ref("base.group_allow_export").id)],
        })

    def test_student_operations(self):
        for role, user in self.roles.items():
            with self.subTest(role=role):
                student = self.student.with_user(user)
                values = {"name": "New " + role, "phone": "5550121"}
                if role in ("manager", "admin", "receptionist"):
                    new = student.create(values)
                    new.write({"guardian_name": "Patel"})
                    self.assertEqual(new.read(["guardian_name"])[0]["guardian_name"], "Patel")
                    new.action_archive()
                    self.assertFalse(new.active)
                    self.assertEqual(student.export_data(["name"])["datas"], [["Aryan Patel"]])
                    html = student.env["ir.actions.report"]._render_qweb_html(
                        "gt_coaching_centre.print_student", student.ids)[0]
                    self.assertIn(b"Aryan Patel", html)
                else:
                    with self.assertRaises(AccessError):
                        student.create(values)
                    with self.assertRaises(AccessError):
                        student.read(["guardian_name"])
                    with self.assertRaises(AccessError):
                        student.write({"phone": "5550121"})
                    with self.assertRaises(AccessError):
                        student.action_archive()
                    with self.assertRaises(AccessError):
                        student.export_data([".id"])
                    with self.assertRaises(AccessError):
                        student.env["ir.actions.report"]._render_qweb_html(
                            "gt_coaching_centre.print_student", student.ids)
                with self.assertRaises(AccessError):
                    student.unlink()

    def test_business_approval_and_settings(self):
        plan = self.plans.create(self.values)
        config = self.staff["gt.coaching.settings"].search([])
        self.assertEqual(len(config), 1)
        for role, user in self.roles.items():
            with self.subTest(role=role):
                settings = config.with_user(user)
                if role == "admin":
                    settings.write({"session_id": False})
                else:
                    with self.assertRaises(AccessError):
                        settings.write({"session_id": False})
                if role in ("admin", "manager"):
                    plan.with_user(user).action_approve()
                    self.assertTrue(self.admission.with_user(user).action_transfer_dialog())
                else:
                    with self.assertRaises(AccessError):
                        plan.with_user(user).action_approve()
                    with self.assertRaises(AccessError):
                        self.admission.with_user(user).action_transfer_dialog()
                if role != "native":
                    self.assertFalse(user.has_group("account.group_account_invoice"))
                    data = self.staff["coaching.dashboard"].with_user(user).snapshot()
                    self.assertEqual("finance" in data, role in ("admin", "manager", "finance"))

    def test_discount_audit(self):
        plan = self.plans.create(dict(self.values, discount=1000, discount_reason="   "))
        with self.assertRaises(ValidationError):
            plan.action_approve()
        self.assertFalse(plan.approved_by)
        plan.discount_reason = "  Merit award  "
        plan.with_user(self.roles["admin"]).action_approve()
        stamp = plan.approved_at
        plan.action_approve()
        self.assertTrue(stamp)
        self.assertEqual(plan.approved_at, stamp)
        self.assertEqual(plan.approved_by, self.roles["admin"])
        self.assertEqual(plan.discount_reason, "Merit award")
        self.assertEqual(plan.net, 29000)
        with self.assertRaises(ValidationError):
            plan.discount_reason = "Revised"
        with self.assertRaises(AccessError):
            plan.unlink()
        for field in ("discount_reason", "admission_id"):
            with self.assertRaises(AccessError):
                plan.with_user(self.roles["finance"]).read([field])
            with self.assertRaises(AccessError):
                plan.with_user(self.roles["finance"]).export_data([field])

    def test_independent_invoicing_rights(self):
        plan = self.plans.create(self.values)
        plan.action_approve()
        for role in ("finance", "native", "manager", "admin"):
            with self.assertRaises(AccessError):
                plan.with_user(self.roles[role]).action_schedule()
        self.assertFalse(plan.installment_ids)
        plan.with_user(self.accountant).action_schedule()
        part = plan.installment_ids[0]
        for role in ("finance", "native", "manager", "admin"):
            with self.assertRaises(AccessError):
                part.with_user(self.roles[role]).action_invoice()
        invoice = part.with_user(self.accountant).action_invoice()
        self.assertTrue(invoice["res_id"])
        with self.assertRaises(AccessError):
            part.read(["move_id"])
        self.assertEqual(part.outstanding, part.amount)
        with self.assertRaises(ValidationError):
            part.with_user(self.accountant).move_id.write({"company_id": self.env.company.id})

    def test_assignment_and_combined_roles(self):
        owner = self.roles["counselor"]
        second = self.roles["finance"]
        second.sudo().write({"group_ids": [Command.link(self.env.ref("gt_coaching_centre.counselor").id)]})
        enquiry = self.staff["gt.coaching.enquiry"].with_user(owner).create({
            "name": "Assigned prospect", "phone": "5550142", "course_id": self.batch.course_id.id,
            "source_id": self.staff["gt.coaching.source"].search([], limit=1).id,
        })
        enquiry.note = "Call on Friday"
        attachment = enquiry.env["ir.attachment"].create({
            "name": "Counselling.txt", "res_model": enquiry._name, "res_id": enquiry.id, "raw": b"Review",
        })
        self.assertEqual(attachment.raw.content, b"Review")
        with self.assertRaises(ValidationError):
            attachment.write({"public": True})
        with self.assertRaises(AccessError):
            attachment.with_user(second).read(["raw"])
        history = enquiry.history_ids
        self.assertTrue(history)
        for obj in (enquiry, history):
            with self.assertRaises(AccessError):
                obj.with_user(second).export_data([".id"])
        enquiry.with_user(self.staff.user).write({"counselor_id": second.id})
        with self.assertRaises(AccessError):
            attachment.read(["raw"])
        self.assertEqual(attachment.with_user(second).raw.content, b"Review")
        self.assertTrue(history.with_user(second).export_data(["summary"])["datas"])
        with self.assertRaises(AccessError):
            history.export_data([".id"])
        with self.assertRaises(AccessError):
            self.student.with_user(second).read(["phone"])
        self.assertFalse(second.has_group("account.group_account_invoice"))

    def test_company_switch_and_wizards(self):
        manager = self.staff.user
        manager.sudo().write({"company_ids": [Command.link(self.env.company.id)]})
        close = self.staff["coaching.admission.close"].create({
            "admission_id": self.admission.id, "outcome": "completed", "reason": "Course ended",
        })
        other = close.with_context(allowed_company_ids=self.env.company.ids)
        with self.assertRaises(AccessError):
            other.read(["reason"])
        with self.assertRaises(AccessError):
            other.action_apply()
        with self.assertRaises(AccessError):
            other.export_data([".id"])
        self.assertEqual(self.admission.state, "active")
        foreign = self.env["res.partner"].create({"name": "Other payer", "company_id": self.env.company.id})
        with self.assertRaisesRegex(UserError, "company crossover"):
            self.plans.with_context(allowed_company_ids=[self.company.id, self.env.company.id]).create(
                dict(self.values, partner_id=foreign.id))

    def test_acceptance_dual_company(self):
        from .test_timetable import setup_academy

        other, _, _, batches, _, _ = setup_academy(self.env)
        manager = self.staff.user
        manager.sudo().write({"company_ids": [Command.link(other.company.id)]})
        foreign = other["coaching.student"].create({"name": "Foreign", "phone": "1234"})
        both = self.staff["coaching.student"].with_context(
            allowed_company_ids=[self.company.id, other.company.id])
        for local, outside in ((self.student, foreign), (foreign, self.student)):
            model = both.with_context(allowed_company_ids=local.company_id.ids)
            self.assertIn(local, model.search([]))
            self.assertNotIn(outside, model.search([]))
            with self.assertRaises(AccessError):
                model.browse(outside.id).read(["phone"])
        for student, batch in [(foreign, self.batch), (self.student, batches[0])]:
            with self.assertRaises(UserError):
                both.env["coaching.admission"].create({
                    "company_id": self.company.id, "student_id": student.id, "batch_id": batch.id,
                    "course_id": self.batch.course_id.id, "agreed_fee": 30000})
        self.assertEqual(self.admission.state, "active")

    def test_acceptance_role_edges(self):
        plan = self.plans.create(self.values)
        plan.action_approve()
        plan.with_user(self.accountant).action_schedule()
        first = plan.installment_ids[0]
        first.with_user(self.accountant).action_invoice()
        for record in (self.admission, self.student, self.admission.membership_ids):
            with self.assertRaises((AccessError, ValidationError)):
                record.unlink()
        with self.assertRaises(AccessError):
            first.with_user(self.roles["faculty"]).export_data(["amount"])
        teacher = self.roles["faculty"]
        for field in ("guardian_phone", "emergency_phone", "education"):
            with self.assertRaises(AccessError):
                self.student.with_user(teacher).read([field])
        self.assertEqual(self.admission.state, "active")
        self.assertFalse(self.admission.membership_ids.end)

    def test_acceptance_currency_scope(self):
        other = type("SecondCompany", (), {"env": self.env})
        test_fees.TestFees.setup_fees.__func__(other)
        other.company.currency_id = self.env.ref("base.USD")
        manager = self.staff.user
        manager.sudo().write({"company_ids": [Command.link(other.company.id)]})
        with self.assertRaises(UserError):
            self.plans.with_context(allowed_company_ids=[self.company.id, other.company.id]).create(
                dict(self.values, structure_id=other.structure.id))
        plan = self.plans.create(self.values)
        plan.action_approve()
        plan.with_user(self.accountant).action_schedule()
        for company, code, expected in [(self.company, "INR", 30000), (other.company, "USD", 0)]:
            data = self.staff["coaching.dashboard"].with_context(
                allowed_company_ids=[company.id]).snapshot()
            self.assertEqual({f["currency"] for f in data["finance"]}, {code})
            self.assertEqual(data["finance"][1]["value"], expected)
