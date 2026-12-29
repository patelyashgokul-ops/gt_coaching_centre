from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase, new_test_user

from .test_timetable import setup_academy


class TestExam(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff, cls.teachers, _, cls.batches, _, cls.vals = setup_academy(cls.env)
        cls.teacher, cls.other = [teacher.user_id for teacher in cls.teachers]
        cls.batches.write({"start_date": "2020-01-01", "end_date": "2099-12-31"})
        cls.start = datetime(2028, 1, 3, 8)
        cls.coordinator = new_test_user(
            cls.env, login=f"exam_{cls.staff.company.id}", groups="gt_coaching_centre.exam",
            context={"no_reset_password": True}, company_id=cls.staff.company.id,
            company_ids=[Command.set(cls.staff.company.ids)],
        )
        cls.exams = cls.staff["coaching.exam"].with_user(cls.coordinator)
        cls.kind = cls.exams.env["coaching.test.type"].create({"name": "Monthly", "code": "MT"})
        cls.schedule = {key: cls.vals[key] for key in ("batch_id", "course_id", "subject_id", "faculty_id")}
        cls.schedule.update(name="GPSC monthly", type_id=cls.kind.id, start=cls.start, maximum=100, threshold=40)
        cls.students = cls.staff["coaching.student"].create([
            {"name": "Aryan Patel", "phone": "5550180"}, {"name": "Riya Shah", "phone": "5550181"},
        ])
        cls.admissions = cls.staff["coaching.admission"].create([
            {"student_id": s.id, "course_id": cls.vals["course_id"],
             "batch_id": cls.vals["batch_id"], "agreed_fee": 30000} for s in cls.students
        ])
        with patch.object(fields.Datetime, "now", return_value=cls.start):
            for admission in cls.admissions:
                admission.action_confirm()

    def setUp(self):
        super().setUp()
        timer = patch.object(fields.Datetime, "now", return_value=self.start + timedelta(hours=9))
        self.now = timer.start()
        self.addCleanup(timer.stop)

