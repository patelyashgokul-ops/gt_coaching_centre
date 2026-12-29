from base64 import b64encode

from psycopg2.errors import UniqueViolation

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import mute_logger


class TestStudent(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.other = cls.env["res.company"].create({"name": "Other Student Academy"})
        cls.users = {}
        for role in ("manager", "receptionist", "faculty", "finance", "counselor", "exam", "outside"):
            company = cls.other if role == "outside" else cls.company
            group = "manager" if role == "outside" else role
            cls.users[role] = new_test_user(
                cls.env, login="student_test_" + role, groups="gt_coaching_centre." + group,
                context={"no_reset_password": True}, company_id=company.id,
                company_ids=[Command.set(company.ids)],
            )
        cls.reception = cls.env["coaching.student"].with_user(cls.users["receptionist"])
        cls.partner = cls.env["res.partner"].create({"name": "Aryan Patel", "company_id": cls.company.id})
        cls.values = {"name": "Aryan Patel", "guardian_phone": "+91 555 0100", "guardian_name": "A. Patel"}
        cls.payload = {"filename": "school.txt", "content": b64encode(b"Private school record").decode()}

    def test_reception_form_and_menu(self):
        ref = self.env.ref
        menu = ref("gt_coaching_centre.menu_all_students")
        self.assertEqual(menu.action.res_model, "coaching.student")
        self.assertEqual(menu.parent_id, ref("gt_coaching_centre.menu_students"))
        for role, user in self.users.items():
            visible = self.env["ir.ui.menu"].with_user(user)._visible_menu_ids()
            self.assertEqual(menu.id in visible, role in ("manager", "receptionist", "outside"))
        form = Form(self.reception)
        form.name = "Aryan Patel"
        form.phone = "5550101"
        form.email = "aryan@example.invalid"
        form.guardian_name = "A. Patel"
        form.guardian_relationship = "Parent"
        form.guardian_phone = "5550100"
        form.emergency_name = "B. Patel"
        form.emergency_phone = "5550102"
        form.education = "Secondary school"
        form.partner_id = self.partner.with_user(self.users["receptionist"])
        student = form.save()
        self.assertTrue(student.code.startswith("STU/"))
        self.assertEqual(student.partner_id, self.partner)
        self.assertEqual(student.with_user(self.users["manager"]).education, "Secondary school")
        self.assertFalse(self.partner.phone)

    def test_required_identity_and_sequence(self):
        for vals in ({"phone": "5550123"}, {"name": "  ", "phone": "123"}, {"name": "Aryan"}, dict(self.values, code="STU/1")):
            with self.assertRaises(ValidationError):
                self.reception.create(vals)
        first, second = self.reception.create([self.values, {"name": "Sibling", "email": "b@example.invalid"}])
        self.assertNotEqual(first.code, second.code)
        for change in ({"code": second.code}, {"company_id": self.other.id}, {"guardian_phone": False}):
            with self.assertRaises(ValidationError):
                first.write(change)
        with self.assertRaises(AccessError):
            first.unlink()
        first.action_archive()
        self.assertNotIn(first, self.reception.search([]))
        self.assertIn(first, self.reception.with_context(active_test=False).search([]))
        first.action_unarchive()

    def test_shared_phone_warns_without_merge(self):
        first = self.reception.create(self.values)
        form = Form(self.reception)
        form.name = "Sibling Patel"
        form.phone = "+91-555-0100"
        self.assertTrue(form.duplicate_warning)
        second = form.save()
        self.assertNotEqual(first.id, second.id)
        self.assertTrue(second.duplicate_warning)
        second.phone = "5550234"
        self.assertFalse(second.duplicate_warning)

    def test_partner_reuse_and_permissions(self):
        before = self.env["res.partner"].search_count([])
        student = self.reception.create(dict(self.values, partner_id=self.partner.id))
        self.assertEqual(before, self.env["res.partner"].search_count([]))
        with self.assertRaises(UniqueViolation), mute_logger("odoo.sql_db"):
            self.reception.create(dict(self.values, partner_id=self.partner.id))
        with self.assertRaises(AccessError):
            student.write({"partner_id": False})
        shared = self.env["res.partner"].create({"name": "Existing shared student", "company_id": False})
        student.with_user(self.users["manager"]).write({"partner_id": shared.id})
        with self.assertRaises(ValidationError):
            shared.write({"company_id": self.other.id})
        with self.assertRaises(ValidationError):
            shared.write({"is_company": True})
        self.assertEqual(student.partner_id, shared)

    def test_company_boundary(self):
        foreign = self.env["res.partner"].create({"name": "Other", "company_id": self.other.id})
        with self.assertRaises(UserError):
            self.reception.create(dict(self.values, partner_id=foreign.id))
        with self.assertRaises(AccessError):
            self.reception.create(dict(self.values, company_id=self.other.id))
        student = self.reception.create(self.values)
        outside = student.with_user(self.users["outside"])
        self.assertNotIn(student.id, outside.search([]).ids)
        with self.assertRaises(AccessError):
            outside.read(["name"])
        with self.assertRaises(AccessError):
            outside.write({"name": "Changed"})
        sibling = outside.create(dict(self.values, company_id=self.other.id))
        self.assertFalse(sibling.duplicate_warning)
        self.assertEqual(sibling.company_id, self.other)

    def test_photo_and_document_boundaries(self):
        # Single pixel PNG fixture, passed in the Odoo 20 RPC binary format.
        photo = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        student = self.reception.create(dict(self.values, photo=photo))
        self.assertTrue(student.with_user(self.users["manager"]).photo)
        attachment = self.env["ir.attachment"].search([
            ("res_model", "=", student._name), ("res_id", "=", student.id), ("res_field", "=", "photo"),
        ])
        self.assertEqual(len(attachment), 1)
        for role in ("outside", "faculty"):
            user = self.users[role]
            with self.assertRaises(AccessError):
                self.env["ir.binary"].with_user(user)._find_record(
                    res_model=student._name, res_id=student.id, field="photo")
            with self.assertRaises(AccessError):
                attachment.with_user(user).read(["raw"])
            with self.assertRaises(AccessError):
                self.env["coaching.student.document"].with_user(user).create({
                    "name": "Unauthorized", "student_id": student.id, "file": self.payload,
                })
        with self.assertRaises(ValidationError):
            self.reception.env["coaching.student.document"].create({
                "name": "No file", "student_id": student.id,
            })

    def test_private_documents(self):
        student = self.reception.create(dict(self.values, document_ids=[
            Command.create({"name": "School record", "file": self.payload}),
        ]))
        doc = student.document_ids
        attachment = self.env["ir.attachment"].search([
            ("res_model", "=", doc._name), ("res_id", "=", doc.id), ("res_field", "=", "file"),
        ])
        self.assertEqual(len(attachment), 1)
        self.assertFalse(attachment.public or attachment.access_token)
        for role in ("receptionist", "manager"):
            user = self.users[role]
            self.assertEqual(doc.with_user(user).file.content, b"Private school record")
            self.assertEqual(attachment.with_user(user).raw.content, b"Private school record")
        for role in ("faculty", "finance", "exam", "counselor", "outside"):
            user = self.users[role]
            for record, field in ((student, "guardian_name"), (doc, "file"), (attachment, "raw")):
                with self.assertRaises(AccessError):
                    record.with_user(user).read([field])
                with self.assertRaises(AccessError):
                    self.env["ir.binary"].with_user(user)._find_record(
                        res_model=record._name, res_id=record.id, field=field)
        for change in ({"public": True}, {"access_token": "test"}, {"res_model": "res.partner"}):
            with self.assertRaises(ValidationError):
                attachment.with_user(self.users["receptionist"]).write(change)
        with self.assertRaises(AccessError):
            attachment.with_user(self.users["receptionist"]).unlink()
        with self.assertRaises(ValidationError):
            doc.write({"student_id": student.id})
        student.action_archive()
        self.assertEqual(doc.file.content, b"Private school record")
