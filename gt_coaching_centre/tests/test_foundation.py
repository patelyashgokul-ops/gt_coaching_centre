from psycopg2.errors import CheckViolation, UniqueViolation

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import mute_logger


class TestFoundation(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({
            "name": "Foundation Academy", "currency_id": cls.env.ref("base.INR").id,
        })
        cls.other = cls.env.company
        cls.users = {}
        for key in ("admin", "manager", "counselor", "receptionist", "faculty", "finance", "exam", "staff"):
            group = "gt_coaching_centre." + key if key != "staff" else "base.group_user"
            cls.users[key] = new_test_user(
                cls.env, login="foundation_" + key, groups=group, context={"no_reset_password": True},
                company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
            )
        cls.manager = cls.users["manager"]
        cls.category = cls.as_role("category").create({"name": "Civil Service", "code": "cs"})
        cls.subject = cls.as_role("subject").create({"name": "General Knowledge", "code": "GK"})
        cls.session = cls.as_role("session").create({
            "name": "Spring", "code": "S1", "start_date": "2027-01-01", "end_date": "2027-06-30",
        })
        cls.values = {
            "name": "GPSC Foundation", "code": " gpsc ", "category_id": cls.category.id,
            "subject_ids": [Command.set(cls.subject.ids)], "standard_fee": 30000, "duration_months": 6,
        }
        cls.course = cls.as_role("course").create(cls.values)

    @classmethod
    def as_role(cls, model, key="manager"):
        return cls.env["gt.coaching." + model].with_user(cls.users[key]).with_context(
            allowed_company_ids=cls.company.ids,
        )

    def test_install_and_defaults(self):
        ref = self.env.ref
        self.assertEqual(ref("gt_coaching_centre.menu_overview").action.res_id,
                         ref("base.module_gt_coaching_centre").id)
        self.assertEqual(ref("gt_coaching_centre.menu_course").parent_id,
                         ref("gt_coaching_centre.menu_config"))
        for company in (self.company, self.other):
            self.assertEqual(self.env["gt.coaching.settings"].search_count([("company_id", "=", company.id)]), 1)
            for kind in ("student", "admission"):
                seq = self.env["ir.sequence"].search([
                    ("code", "=", "gt.coaching." + kind), ("company_id", "=", company.id)])
                self.assertEqual(len(seq), 1)
                self.assertEqual(seq.padding, 5)
        self.assertEqual(self.course.code, "GPSC")
        self.assertEqual(self.course.duration_months, 6)
        self.assertEqual(self.course.standard_fee, 30000)
        self.assertEqual(self.course.currency_id, ref("base.INR"))

    def test_roles_and_existing_data(self):
        for key, user in self.users.items():
            self.assertFalse(user.has_group("account.group_account_manager"), key)
            model = self.as_role("course", key)
            if key == "staff":
                with self.assertRaises(AccessError):
                    model.search([])
                continue
            self.assertEqual(model.search([]).ids, self.course.ids, key)
            self.assertEqual("standard_fee" in model.fields_get(), key in ("manager", "admin", "finance"))
            if key not in ("manager", "admin"):
                with self.assertRaises(AccessError):
                    model.browse(self.course.id).write({"name": "Disallowed"})
                with self.assertRaises(AccessError):
                    model.create(dict(self.values, code="NEW"))
        with self.assertRaises(AccessError):
            self.as_role("course", "faculty").browse(self.course.id).read(["standard_fee"])
        with self.assertRaises(AccessError):
            self.course.unlink()

    def test_constraints(self):
        with mute_logger("odoo.sql_db"):
            for record in (self.category, self.subject, self.session, self.course):
                with self.assertRaises(UniqueViolation):
                    record.copy({"code": " " + record.code.lower()})
            for changes in ({"duration_months": 0}, {"duration_months": -1}):
                with self.assertRaises(CheckViolation):
                    self.course.write(changes)
                    self.env.flush_all()
            with self.assertRaises(CheckViolation):
                self.session.write({"end_date": "2026-12-31"})
                self.env.flush_all()
        with self.assertRaises(ValidationError):
            self.course.write({"code": "   "})
        for changes in ({"standard_fee": -1}, {"standard_fee": -0.001}, {"duration_months": 2.5}):
            with self.assertRaises(ValidationError):
                self.course.write(changes)
        self.course.write({"standard_fee": 0})
        self.assertEqual(self.course.standard_fee, 0)

    def test_company_isolation(self):
        # Keep repeated codes independent of existing customer and timetable data.
        isolated = self.env["res.company"].create({"name": "Foundation isolation fixture"})
        foreign = self.env["gt.coaching.category"].create({
            "name": "Other", "code": self.category.code, "company_id": isolated.id,
        })
        self.assertNotIn(foreign.id, self.as_role("category").search([]).ids)
        with self.assertRaises(AccessError):
            foreign.with_user(self.manager).read(["name"])
        with self.assertRaises(AccessError):
            self.as_role("subject").create({"name": "Other", "code": "ZZ", "company_id": self.other.id})
        with self.assertRaises(ValidationError):
            self.course.write({"company_id": self.other.id})
        with self.assertRaises(UserError):
            self.course.sudo().write({"category_id": foreign.id})
        outside = self.env["gt.coaching.subject"].create({"name": "Other", "code": "GK", "company_id": isolated.id})
        with self.assertRaises(UserError):
            self.course.sudo().write({"subject_ids": [Command.link(outside.id)]})
        sequences = self.as_role("course").env["ir.sequence"].search([("code", "=", "gt.coaching.student")])
        self.assertEqual(sequences.company_id, self.company)

    def test_archive_and_restore(self):
        for record in (self.category, self.subject):
            with self.assertRaises(ValidationError):
                record.action_archive()
        self.course.action_archive()
        self.subject.action_archive()
        with self.assertRaises(ValidationError):
            self.course.action_unarchive()
        self.subject.action_unarchive()
        self.course.action_unarchive()
        self.assertEqual(self.course.subject_ids, self.subject)

    def test_company_settings(self):
        settings = self.as_role("settings", "admin").search([])
        self.assertEqual(settings.company_id, self.company)
        settings.write({"session_id": self.session.id})
        with self.assertRaises(ValidationError):
            self.session.action_archive()
        with self.assertRaises(AccessError):
            settings.with_user(self.manager).write({"session_id": False})
        settings.write({"session_id": False})
        self.session.action_archive()
        with self.assertRaises(ValidationError):
            settings.write({"session_id": self.session.id})

    def test_menu_and_form_access(self):
        ref = self.env.ref
        for role in self.users:
            model = self.as_role("course", role)
            visible = model.env["ir.ui.menu"]._visible_menu_ids()
            for menu, expected in (
                ("menu_course", role != "staff"),
                ("menu_settings", role in ("admin", "manager")),
                ("menu_roles", role == "admin"),
                ("menu_overview", False),
            ):
                self.assertEqual(ref("gt_coaching_centre." + menu).id in visible, expected, (role, menu))
            if role != "staff":
                arch = model.get_view(view_type="form")["arch"]
                self.assertEqual("standard_fee" in arch, role in ("admin", "manager", "finance"))

    def test_archived_records_and_code_reuse(self):
        self.course.action_archive()
        with self.assertRaises(UniqueViolation), mute_logger("odoo.sql_db"):
            self.as_role("course").create(self.values)
        self.category.action_archive()
        with self.assertRaises(ValidationError):
            self.course.action_unarchive()
        self.category.action_unarchive()
        self.course.action_unarchive()
        self.assertEqual(self.as_role("course", "faculty").search([]).ids, self.course.ids)

    def test_role_assignment(self):
        target = self.users["staff"]
        wizard = self.as_role("role.assignment", "admin").create({"user_id": target.id, "role": "finance"})
        wizard.action_apply()
        self.assertTrue(target.has_group("gt_coaching_centre.finance"))
        self.assertFalse(target.has_group("account.group_account_manager"))
        wizard.operation = "revoke"
        wizard.action_apply()
        self.assertFalse(target.has_group("gt_coaching_centre.finance"))
        with self.assertRaises(AccessError):
            wizard.with_user(self.manager).action_apply()
        target.write({"company_ids": [Command.link(self.other.id)]})
        with self.assertRaises(ValidationError):
            wizard.action_apply()

    def test_acceptance_configuration(self):
        session = self.as_role("session")
        vals = dict(name="Winter", code="WIN", start_date="2027-11-01", end_date="2027-10-01")
        with mute_logger("odoo.sql_db"), self.assertRaises(CheckViolation):
            session.create(vals)
            self.env.flush_all()
        winter = session.create(dict(vals, end_date="2027-12-31"))
        self.assertIn(winter, session.search([]))
        self.assertEqual(self.course.subject_ids, self.subject)
        with self.assertRaises(AccessError):
            self.course.with_user(self.users["receptionist"]).duration_months = 3
        admin = self.users["admin"]
        admin.write({"company_ids": [Command.link(self.other.id)]})
        foreign = self.env["gt.coaching.session"].create(dict(
            vals, end_date="2027-12-31", company_id=self.other.id))
        settings = self.as_role("settings", "admin")
        for company, term in [(self.company, winter), (self.other, foreign)]:
            settings.with_context(allowed_company_ids=company.ids).search([]).session_id = term
        for company, term in [(self.company, winter), (self.other, foreign), (self.company, winter)]:
            record = settings.with_context(allowed_company_ids=company.ids).search([])
            self.assertEqual(record.session_id, term)
        with self.assertRaises((UserError, AccessError)):
            record.session_id = foreign
