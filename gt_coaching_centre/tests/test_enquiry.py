from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, new_test_user

from .test_timetable import setup_academy


class TestEnquiry(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff, cls.teachers, cls.rooms, cls.batches, _, cls.booking = setup_academy(cls.env)
        cls.company = cls.staff.company
        cls.owners = [new_test_user(
            cls.env, login=f"enquiry_{cls.company.id}_{i}", groups="gt_coaching_centre.counselor",
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
            context={"no_reset_password": True},
        ) for i in range(2)]
        cls.model = cls.staff["gt.coaching.enquiry"].with_user(cls.owners[0])
        cls.demo = cls.model.env["gt.coaching.demo"]
        cls.source = cls.model.env["gt.coaching.source"].search([("code", "=", "VISIT")])
        cls.values = {"name": "Aryan Patel", "phone": "+91 555-0180", "course_id": cls.booking["course_id"],
                      "source_id": cls.source.id}
        cls.lead = cls.model.create(cls.values)
        cls.slot = {key: cls.booking[key] for key in ("start", "end", "faculty_id", "room_id", "subject_id")}
        cls.slot["enquiry_id"] = cls.lead.id

    def test_forms_and_followup(self):
        form = Form(self.model)
        form.name = "Aryan Patel"
        form.phone = "915550180"
        self.assertTrue(form.duplicate)
        form.course_id = self.model.env["gt.coaching.course"].browse(self.booking["course_id"])
        form.source_id = self.source
        lead = form.save()
        self.assertEqual(lead.counselor_id, self.owners[0])
        self.assertNotEqual(lead, self.lead)
        when = fields.Datetime.now() + timedelta(days=1)
        with Form(lead) as edit:
            edit.stage = "contacted"
            edit.followup_at = when
            edit.note = "Call after school"
        lead.write({"stage": "interested", "followup_at": False, "note": "Ready for demo"})
        self.assertIn("Call after school", " ".join(lead.history_ids.mapped("summary")))
        self.assertEqual(len(lead.history_ids), 3)
        self.assertIn("kanban", self.model.get_view(view_type="kanban")["arch"])
        self.assertIn("calendar", self.demo.get_view(view_type="calendar")["arch"])
        self.assertIn(lead, self.model.search([("followup_at", "=", False)]))

    def test_lost_and_reopen(self):
        with self.assertRaises(ValidationError):
            self.lead.write({"stage": "lost", "lost_reason": " "})
        self.lead.write({"followup_at": fields.Datetime.now()})
        self.lead.write({"stage": "lost", "lost_reason": "Timing unsuitable"})
        self.assertFalse(self.lead.followup_at)
        with self.assertRaises(AccessError):
            self.lead.action_reopen()
        with self.assertRaises(ValidationError):
            self.lead.write({"stage": "new"})
        with self.assertRaises(ValidationError):
            self.demo.create(self.slot)
        self.lead.with_user(self.staff.user).action_reopen()
        self.assertEqual(self.lead.stage, "new")
        self.assertFalse(self.lead.lost_reason)
        self.assertIn("Timing unsuitable", " ".join(self.lead.history_ids.mapped("summary")))

    def test_assignment_and_history_privacy(self):
        demo = self.demo.create(self.slot)
        event = self.lead.history_ids[0]
        for user in (self.owners[1], self.teachers[0].user_id):
            for record, field in ((self.lead, "phone"), (event, "summary"), (demo, "feedback")):
                with self.assertRaises(AccessError):
                    record.with_user(user).read([field])
        with self.assertRaises(AccessError):
            self.lead.write({"counselor_id": self.owners[1].id})
        with self.assertRaises(AccessError):
            self.demo.with_user(self.owners[1]).create(self.slot)
        with self.assertRaises(AccessError):
            event.write({"summary": "Changed"})
        self.lead.with_user(self.staff.user).write({"counselor_id": self.owners[1].id})
        self.assertEqual(self.lead.with_user(self.owners[1]).phone, self.values["phone"])
        with self.assertRaises(AccessError):
            self.lead.read(["phone"])
        with self.assertRaises(AccessError):
            demo.read(["start"])

    def test_required_and_company(self):
        for vals in ({"phone": " - "}, {"name": " "}, {"stage": "converted"}):
            with self.assertRaises(ValidationError):
                self.model.create({**self.values, **vals})
        with self.assertRaises(UserError):
            self.model.create(dict(self.values, counselor_id=self.teachers[0].user_id.id))
        other = self.env["gt.coaching.source"].search([("company_id", "=", self.env.company.id)], limit=1)
        self.assertTrue(other)
        with self.assertRaises(UserError):
            self.model.create(dict(self.values, source_id=other.id))
        outside = self.lead.with_context(allowed_company_ids=self.env.company.ids)
        with self.assertRaises(AccessError):
            outside.read(["phone"])

    def test_conversion_review_only(self):
        with self.assertRaises(ValidationError):
            self.lead.action_review_conversion()
        self.lead.write({"stage": "interested"})
        action = self.lead.action_review_conversion()
        self.assertEqual((action["res_model"], action["res_id"]), (self.lead._name, self.lead.id))
        self.assertEqual(self.lead.stage, "interested")
        with self.assertRaises(ValidationError):
            self.lead.write({"stage": "converted"})
        self.assertEqual(self.batches[0].occupied, 0)

    def test_schedule_form_and_cancel(self):
        context = self.lead.action_schedule_demo()["context"]
        form = Form(self.demo.with_context(**context))
        form.subject_id = self.demo.env["gt.coaching.subject"].browse(self.slot["subject_id"])
        form.faculty_id = self.demo.env["gt.coaching.faculty"].browse(self.slot["faculty_id"])
        form.room_id = self.demo.env["gt.coaching.room"].browse(self.slot["room_id"])
        form.start = fields.Datetime.to_datetime(self.slot["start"])
        form.end = fields.Datetime.to_datetime(self.slot["end"])
        demo = form.save()
        slot = demo.sudo().booking_id.with_user(self.staff.user)
        self.assertEqual(slot.kind, "demo")
        self.assertFalse(slot.batch_id)
        self.assertNotIn("Aryan", slot.with_user(self.teachers[0].user_id).name)
        with self.assertRaises(ValidationError):
            slot.write({"state": "cancelled"})
        with self.assertRaises(ValidationError):
            self.lead.write({"stage": "lost", "lost_reason": "Conflict"})
        with self.assertRaises(ValidationError):
            demo.write({"state": "cancelled"})
        demo.write({"state": "cancelled", "change_reason": "Requested by family"})
        self.assertEqual(slot.state, "cancelled")
        self.staff["gt.coaching.booking"].create(self.booking)
        self.assertIn("Requested by family", " ".join(self.lead.history_ids.mapped("summary")))

    def test_conflict_and_reschedule(self):
        with self.assertRaises(ValidationError):
            self.demo.create(dict(self.slot, end=self.slot["start"]))
        self.staff["gt.coaching.booking"].create(self.booking)
        for changes in ({"faculty_id": self.teachers[1].id}, {"room_id": self.rooms[1].id}):
            with self.assertRaisesRegex(ValidationError, "already booked"):
                self.demo.create({**self.slot, **changes})
        demo = self.demo.create(dict(self.slot, start="2028-01-03 09:00:00", end="2028-01-03 10:00:00"))
        other = self.model.create(dict(self.values, name="Different prospect"))
        with self.assertRaisesRegex(ValidationError, "already booked"):
            self.demo.create(dict(self.slot, enquiry_id=other.id, start=demo.start, end=demo.end))
        with self.assertRaises(ValidationError):
            demo.write({"start": "2028-01-03 09:15:00"})
        with self.assertRaises(ValidationError):
            demo.write({"start": self.slot["start"], "change_reason": "Clash"})
        self.assertEqual(demo.start.hour, 9)
        demo.write({"start": "2028-01-03 09:15:00", "change_reason": "Travel delay"})
        self.assertEqual(demo.sudo().booking_id.start.minute, 15)
        self.assertIn("Travel delay", " ".join(self.lead.history_ids.mapped("summary")))
        self.assertFalse(demo.change_reason)

    def test_outcomes(self):
        start = fields.Datetime.now() - timedelta(days=1)
        self.staff["gt.coaching.availability"].create({
            "faculty_id": self.teachers[0].id, "start": start, "end": start + timedelta(hours=3),
        })
        for index, outcome in enumerate(("attended", "absent")):
            demo = self.demo.create(dict(self.slot, start=start + timedelta(hours=index),
                                         end=start + timedelta(hours=index + 1)))
            demo.write({"state": outcome, "feedback": "Recorded outcome"})
            self.assertEqual(demo.state, outcome)
            with self.assertRaises(ValidationError):
                demo.write({"state": "scheduled"})
        self.assertIn("Recorded outcome", " ".join(self.lead.history_ids.mapped("summary")))

    def test_followup_queue_and_completion(self):
        self.lead.write({"followup_at": fields.Datetime.now() - timedelta(hours=2)})
        domain = [("followup_at", "!=", False), ("followup_at", "<=", "now"),
                  ("stage", "not in", ["lost", "converted"])]
        self.assertIn(self.lead, self.model.search(domain))
        with self.assertRaises(AccessError):
            self.lead.with_user(self.owners[1]).action_complete_followup()
        self.lead.action_complete_followup()
        self.assertNotIn(self.lead, self.model.search(domain))
        self.assertEqual(self.lead.stage, "contacted")
        self.assertIn("Completed follow-up", self.lead.history_ids[0].summary)
        with self.assertRaises(ValidationError):
            self.lead.action_complete_followup()

    def test_future_outcome_and_link_protection(self):
        start = fields.Datetime.now() + timedelta(days=3)
        end = start + timedelta(hours=1)
        self.staff["gt.coaching.availability"].create({
            "faculty_id": self.teachers[0].id, "start": start, "end": end,
        })
        demo = self.demo.create(dict(self.slot, start=start, end=end))
        with self.assertRaises(ValidationError):
            demo.write({"state": "attended"})
        with self.assertRaises(ValidationError):
            demo.write({"booking_id": False})
        with self.assertRaises(AccessError):
            demo.unlink()
        self.assertEqual(demo.state, "scheduled")
        self.assertEqual(demo.sudo().booking_id.state, "scheduled")
        with self.assertRaises(AccessError):
            self.model.env["gt.coaching.enquiry.event"].create({
                "enquiry_id": self.lead.id, "actor_id": self.staff.uid, "summary": "Forged history",
            })

    def test_source_configuration(self):
        sources = self.staff["gt.coaching.source"]
        self.assertEqual(set(sources.search([]).mapped("code")), {"VISIT", "CALL", "REF"})
        new_source = sources.create({"name": "School fair", "code": "FAIR"})
        enquiry = self.model.create(dict(self.values, source_id=new_source.id))
        self.assertEqual(enquiry.source_id, new_source)
        with self.assertRaises(AccessError):
            enquiry.source_id.write({"name": "Edited"})
        new_source.action_archive()
        self.assertEqual(enquiry.source_id.name, "School fair")
        with self.assertRaises(ValidationError):
            self.model.create(dict(self.values, source_id=new_source.id))

    def test_acceptance_intake(self):
        from psycopg2.errors import NotNullViolation, UniqueViolation
        from odoo.tools import mute_logger

        now = fields.Datetime.now()
        lead = self.model.create(dict(self.values, followup_at=now + timedelta(days=1)))
        self.assertEqual((lead.name, lead.phone, lead.course_id.id, lead.source_id, lead.stage,
                          lead.company_id, lead.counselor_id),
                         (self.values["name"], self.values["phone"], self.values["course_id"],
                          self.source, "new", self.company, self.owners[0]))
        self.assertTrue(lead.followup_at)
        with mute_logger("odoo.sql_db"), self.assertRaises((ValidationError, UniqueViolation)):
            self.staff["gt.coaching.source"].create({"name": "Duplicate", "code": "VISIT"})
        with mute_logger("odoo.sql_db"), self.assertRaises((ValidationError, NotNullViolation)):
            self.model.create(dict(self.values, course_id=False))
        for stage in ("contacted", "interested"):
            lead.stage = stage
            for view in ("kanban", "list", "form"):
                self.assertIn("stage", self.model.get_view(view_type=view)["arch"])
                self.assertEqual(self.model.search_read([("id", "=", lead.id)], ["stage"])[0]["stage"], stage)
        self.assertFalse(self.staff["coaching.admission"].search_count([]))

    def test_acceptance_demo_slots(self):
        with self.assertRaises(ValidationError):
            self.demo.create(dict(self.slot, start=self.slot["end"], end=self.slot["start"]))
        demo = self.demo.create(self.slot)
        self.assertEqual(demo.enquiry_id, self.lead)
        for key in ("start", "end", "faculty_id", "room_id"):
            self.assertEqual(demo[key], demo.sudo().booking_id[key])
        other = self.model.create(dict(self.values, name="Sibling"))
        for change in ({"faculty_id": self.teachers[1].id}, {"room_id": self.rooms[1].id}):
            with self.assertRaises(ValidationError):
                self.demo.create(dict(self.slot, enquiry_id=other.id, **change))
        with self.assertRaises(ValidationError):
            demo.write({"state": "cancelled"})
        demo.write({"start": "2028-01-03 11:00:00", "end": "2028-01-03 12:00:00",
                    "change_reason": "New class time"})
        self.staff["gt.coaching.booking"].create(self.booking)
        self.assertIn("New class time", " ".join(self.lead.history_ids.mapped("summary")))
