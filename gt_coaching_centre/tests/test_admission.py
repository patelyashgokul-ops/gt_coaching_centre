from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, new_test_user

from .test_timetable import setup_academy


class TestAdmission(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff, cls.teachers, cls.rooms, cls.batches, _, cls.slot = setup_academy(cls.env)
        cls.batches.write({"start_date": "2020-01-01", "end_date": "2099-12-31"})
        cls.batch = cls.batches[0]
        cls.course = cls.batch.course_id
        cls.reception, cls.counselor = [new_test_user(
            cls.env, login=f"admit_{role}_{cls.staff.company.id}", groups="gt_coaching_centre." + role,
            context={"no_reset_password": True}, company_id=cls.staff.company.id,
            company_ids=[Command.set(cls.staff.company.ids)],
        ) for role in ("receptionist", "counselor")]
        cls.model = cls.staff["coaching.admission"]
        cls.drafts = cls.model.with_user(cls.reception)
        cls.student = cls.staff["coaching.student"].create({"name": "Aryan Patel", "phone": "5550180"})
        cls.values = {"student_id": cls.student.id, "course_id": cls.course.id,
                      "batch_id": cls.batch.id, "agreed_fee": 30000}
        cls.lead = cls.staff["gt.coaching.enquiry"].with_user(cls.counselor).create({
            "name": cls.student.name, "phone": cls.student.phone, "course_id": cls.course.id,
            "source_id": cls.staff["gt.coaching.source"].search([], limit=1).id,
        })
        cls.lead.stage = "interested"

    def test_number_only_on_confirmation(self):
        seq = self.env["ir.sequence"].search([
            ("company_id", "=", self.staff.company.id), ("code", "=", "gt.coaching.admission"),
        ])
        seq.ensure_one()
        before = seq.number_next_actual
        draft, sibling = self.drafts.create([self.values, self.values]).with_user(self.staff.user)
        self.assertNotEqual(draft.name, sibling.name)
        self.assertTrue(draft.number_pending)
        self.assertFalse(draft.confirmed_at)
        seq.invalidate_recordset()
        self.assertEqual(seq.number_next_actual, before)
        with self.assertRaises(ValidationError):
            draft.write({"number_pending": False})
        draft.action_confirm()
        self.assertEqual(draft.name, f"ADM/{before:05d}")
        self.assertFalse(draft.number_pending)
        self.assertEqual(draft.confirmed_at, draft.membership_ids.start)
        identity = (draft.name, draft.confirmed_at)
        draft.action_confirm()
        self.assertEqual((draft.name, draft.confirmed_at), identity)
        with self.assertRaises(ValidationError):
            sibling.action_confirm()
        self.assertTrue(sibling.number_pending)
        seq.invalidate_recordset()
        self.assertEqual(seq.number_next_actual, before + 1)

    def test_missing_number_sequence_keeps_draft(self):
        seq = self.env["ir.sequence"].search([
            ("company_id", "=", self.staff.company.id), ("code", "=", "gt.coaching.admission"),
        ])
        seq.active = False
        draft = self.model.create(self.values)
        with self.assertRaises(ValidationError):
            draft.action_confirm()
        self.assertEqual(draft.state, "draft")
        self.assertTrue(draft.number_pending)
        self.assertFalse(draft.confirmed_at or draft.membership_ids)

    def test_last_eight_available(self):
        students = self.staff["coaching.student"].create([
            {"name": f"GPSC student {i}", "phone": str(1000+i)} for i in range(31)
        ])
        admissions = self.drafts.create([dict(self.values, student_id=s.id) for s in students])
        for admission in admissions.with_user(self.staff.user):
            admission.action_confirm()
        self.assertEqual((self.batch.occupied, self.batch.available), (31, 9))
        form = Form(self.drafts)
        form.student_id = self.student.with_user(self.reception)
        form.course_id = self.course.with_user(self.reception)
        form.batch_id = self.batch.with_user(self.reception)
        form.agreed_fee = 30000
        draft = form.save()
        self.assertEqual(self.batch.available, 9)
        admission = draft.with_user(self.staff.user)
        admission.action_confirm()
        admission.action_confirm()
        self.assertEqual((self.batch.occupied, self.batch.available), (32, 8))
        self.assertEqual(self.model.search_count([("state", "=", "active")]), 32)
        self.assertEqual(len(admission.membership_ids), 1)
        self.assertEqual(self.student.admission_count, 1)
        self.assertEqual(self.batch.admission_count, 32)
        for record in (self.student, self.batch):
            self.assertIn(admission, self.model.search(record.action_admissions()["domain"]))

    def test_permissions_and_archive(self):
        draft = self.drafts.create(self.values)
        with self.assertRaises(AccessError):
            draft.action_confirm()
        with self.assertRaises(ValidationError):
            draft.write({"state": "active"})
        with self.assertRaises(ValidationError):
            self.student.action_archive()
        with self.assertRaises(AccessError):
            draft.unlink()
        with self.assertRaises(AccessError):
            draft.with_user(self.teachers[0].user_id).read(["agreed_fee"])
        with self.assertRaises(AccessError):
            draft.with_user(self.counselor).read(["student_id"])
        draft.with_user(self.staff.user).action_confirm()
        with self.assertRaises(ValidationError):
            draft.write({"agreed_fee": 1})
        with self.assertRaises(AccessError):
            draft.event_ids[0].write({"description": "Altered"})

    def test_direct_enquiry_and_idempotency(self):
        self.lead.action_handoff()
        self.lead.action_handoff()
        source = self.drafts.env["gt.coaching.handoff"].search([])
        self.assertEqual(len(source), 1)
        self.assertEqual(source.phone, self.student.phone)
        with self.assertRaises(AccessError):
            source.read(["enquiry_id"])
        with self.assertRaises(AccessError):
            self.lead.with_user(self.reception).read(["note"])
        action = source.action_draft()
        form = Form(self.drafts.with_context(**action["context"]))
        form.student_id = self.student.with_user(self.reception)
        form.batch_id = self.batch.with_user(self.reception)
        form.agreed_fee = 30000
        draft = form.save()
        self.assertEqual(draft.handoff_id, source)
        self.assertEqual(self.lead.stage, "interested")
        self.assertEqual(source.action_draft()["res_id"], draft.id)
        with self.assertRaises(ValidationError):
            self.drafts.create(dict(self.values, handoff_id=source.id))
        draft.with_user(self.staff.user).action_confirm()
        self.assertEqual(self.lead.stage, "converted")
        self.assertEqual(source.action_draft()["res_id"], draft.id)
        self.assertEqual(self.batch.occupied, 1)

    def test_demo_link(self):
        now = fields.Datetime.now()
        start = now - timedelta(days=1)
        end = start + timedelta(hours=1)
        self.staff["gt.coaching.availability"].create({
            "faculty_id": self.teachers[0].id, "start": start, "end": end,
        })
        demo = self.lead.env["gt.coaching.demo"].create({
            "enquiry_id": self.lead.id, "start": start, "end": end, "faculty_id": self.teachers[0].id,
            "subject_id": self.slot["subject_id"], "room_id": self.rooms[0].id,
        })
        with self.assertRaises(ValidationError):
            demo.action_handoff()
        demo.state = "attended"
        demo.action_handoff()
        source = self.staff["gt.coaching.handoff"].search([])
        self.assertEqual(source.demo_id, demo)
        draft = self.drafts.create(dict(self.values, handoff_id=source.id))
        draft.with_user(self.staff.user).action_confirm()
        self.assertEqual(self.lead.stage, "converted")
        self.assertEqual(draft.student_id, self.student)

    def test_closure(self):
        for outcome in ("completed", "cancelled"):
            admission = self.model.create(self.values)
            admission.action_confirm()
            period = admission.membership_ids
            with self.assertRaises(ValidationError):
                admission._close(outcome, "  ")
            wizard = self.staff["coaching.admission.close"].create({
                "admission_id": admission.id, "outcome": outcome, "reason": "Requested closure",
            })
            wizard.action_apply()
            self.assertEqual(admission.state, outcome)
            self.assertEqual(period.end, admission.closed_at)
            self.assertEqual(admission.membership_ids, period)
            self.assertEqual(self.batch.available, 40)
            self.assertEqual(len(admission.event_ids), 3)
            with self.assertRaises(ValidationError):
                admission.action_confirm()

    def test_duplicate_and_distinct_course(self):
        admission = self.model.create(self.values)
        admission.action_confirm()
        with self.assertRaises(ValidationError):
            self.model.create(dict(self.values, batch_id=self.batches[1].id))
        course = self.course.copy({"code": "OTHER", "subject_ids": [Command.set(self.course.subject_ids.ids)]})
        batch = self.batch.copy({"code": "OTHER", "course_id": course.id,
                                 "faculty_ids": [Command.set(self.teachers.ids)]})
        with self.assertRaises(ValidationError):
            self.model.create(dict(self.values, batch_id=batch.id))
        self.model.create(dict(self.values, batch_id=batch.id, course_id=course.id)).action_confirm()
        self.assertEqual(self.student.admission_count, 2)

    def test_full_rollback_and_invalid_data(self):
        self.batch.capacity = 1
        self.lead.action_handoff()
        source = self.staff["gt.coaching.handoff"].search([])
        draft = self.model.create(dict(self.values, handoff_id=source.id))
        other = self.staff["coaching.student"].create({"name": "Other", "phone": "555"})
        self.model.create(dict(self.values, student_id=other.id)).action_confirm()
        with self.assertRaises(ValidationError):
            draft.action_confirm()
        self.assertFalse(draft.membership_ids)
        self.assertEqual(draft.state, "draft")
        self.assertEqual(self.lead.stage, "interested")
        self.assertEqual(self.batch.available, 0)
        with self.assertRaises(ValidationError):
            self.model.create(dict(self.values, agreed_fee=-1))
        with self.assertRaises(AccessError):
            self.model.create(dict(self.values, company_id=self.env.company.id))
        self.batches[1].write({"start_date": "2090-01-01"})
        with self.assertRaises(ValidationError):
            self.model.create(dict(self.values, batch_id=self.batches[1].id))

    def test_cancel_draft_retry_and_invalid_fee(self):
        self.lead.action_handoff()
        source = self.staff["gt.coaching.handoff"].search([])
        self.assertEqual(self.student.admission_count, 0)
        original = self.model.create(dict(self.values, handoff_id=source.id))
        self.assertEqual(self.student.admission_count, 1)
        original._close("cancelled", "Incorrect initial selection")
        self.assertFalse(original.membership_ids)
        self.assertEqual(self.lead.stage, "interested")
        self.assertFalse(source.action_draft()["res_id"])
        replacement = self.model.create(dict(self.values, handoff_id=source.id))
        replacement.action_confirm()
        self.assertEqual(self.student.admission_count, 2)
        self.assertEqual(source.action_draft()["res_id"], replacement.id)
        self.assertEqual(self.batch.occupied, 1)
        for value in (None, -0.001, "bad", float("inf")):
            with self.assertRaises(ValidationError):
                self.drafts.create(dict(self.values, agreed_fee=value))

    def test_stale_source_rollback(self):
        self.lead.action_handoff()
        source = self.staff["gt.coaching.handoff"].search([])
        draft = self.model.create(dict(self.values, handoff_id=source.id))
        with self.assertRaises(ValidationError):
            self.lead.write({"course_id": self.course.id})
        with self.assertRaises(ValidationError):
            self.lead.write({"stage": "lost", "lost_reason": "No longer interested"})
        self.batch.action_archive()
        with self.assertRaises(ValidationError):
            draft.action_confirm()
        self.assertEqual(self.lead.stage, "interested")
        self.assertEqual(draft.state, "draft")
        self.assertFalse(draft.membership_ids)

    def test_acceptance_full_and_capacity(self):
        students = self.staff["coaching.student"].create([
            {"name": f"Seat {n}", "phone": str(1234500+n)} for n in range(40)
        ])
        admissions = self.model.create([dict(self.values, student_id=s.id) for s in students])
        for admission in admissions[:32]:
            admission.action_confirm()
        with self.assertRaises(ValidationError):
            self.batch.capacity = 31
        self.batch.capacity = 32
        self.assertEqual((self.batch.occupied, self.batch.available), (32, 0))
        self.batch.capacity = 40
        draft = self.drafts.create(self.values).with_user(self.staff.user)
        for admission in admissions[32:]:
            admission.action_confirm()
        self.assertFalse(draft.handoff_id or draft.membership_ids)
        with self.assertRaises(ValidationError):
            draft.action_confirm()
        self.assertEqual((draft.state, self.batch.occupied), ("draft", 40))
        self.assertFalse(draft.membership_ids)
        self.batches[1].action_archive()
        with self.assertRaises(ValidationError):
            self.model.create(dict(self.values, batch_id=self.batches[1].id))

    def test_acceptance_intake_analysis(self):
        second = self.course.copy({"code": "LANG", "name": "IELTS",
                                   "subject_ids": [Command.set(self.course.subject_ids.ids)]})
        batch = self.batch.copy({"course_id": second.id, "code": "LANG",
                                 "faculty_ids": [Command.set(self.teachers.ids)]})
        leads = self.lead.env["gt.coaching.enquiry"]
        for c in (self.course, second):
            leads.create({"name": "Visitor", "phone": "5550022", "course_id": c.id,
                          "source_id": self.lead.source_id.id})
        for b in (self.batch, batch):
            self.model.create(dict(self.values, course_id=b.course_id.id, batch_id=b.id)).action_confirm()
        for model, expected in [(leads, [1, 2]), (self.model, [1, 1])]:
            groups = model._read_group([], ["course_id"], ["__count"])
            self.assertEqual(sorted(n for course, n in groups), expected)
            for course, n in groups:
                self.assertEqual(model.search_count([("course_id", "=", course.id)]), n)
        self.assertEqual(len(self.model.search([]).membership_ids), 2)

    def test_acceptance_absent_demo(self):
        start = fields.Datetime.now() - timedelta(days=2)
        end = start + timedelta(hours=1)
        self.staff["gt.coaching.availability"].create({
            "faculty_id": self.teachers[0].id, "start": start, "end": end})
        demo = self.lead.env["gt.coaching.demo"].create({
            "enquiry_id": self.lead.id, "start": start, "end": end, "faculty_id": self.teachers[0].id,
            "subject_id": self.slot["subject_id"], "room_id": self.rooms[0].id,
        })
        demo.write({"state": "absent", "feedback": "Did not attend"})
        with self.assertRaises(ValidationError):
            demo.action_handoff()
        self.assertEqual(demo.state, "absent")
        self.assertFalse(self.staff["gt.coaching.handoff"].search([]))
