from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase
from .common import Centre, clock


class TestCentre(Centre, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_centre(cls.__new__(cls)) if False else None

    def setUp(self):
        super().setUp()
        frozen = clock(0)
        frozen.start()
        self.addCleanup(frozen.stop)
        self.setup_centre()

    def test_admission(self):
        self.assertEqual(self.demo.action_enroll(self.a.id)['res_id'], self.e.id)
        self.assertEqual(self.a.occupied, 1)
        self.assertTrue(self.inquiry().duplicate)
        self.assertFalse(self.guest.attendance_ids)
        self.guest = self.session(self.b, 3)
        d = self.book(self.inquiry())
        self.guest.action_cancel()
        self.assertEqual(d.state, 'cancelled')
        self.session(self.a, 4)
        with self.assertRaises(UserError), self.cr.savepoint():
            self.session(self.a, 4.5)
        with self.assertRaises(UserError):
            self.a.action_close()

    def test_security(self):
        for role in ('faculty','other','counselor'):
            with self.assertRaises(AccessError):
                self.a.with_user(self.users[role]).write({'capacity': 7})
            with self.assertRaises(AccessError):
                self.e.with_user(self.users[role]).action_progress()
        self.assertFalse(self.model('session','other').search([]))
        with self.assertRaises(AccessError):
            self.model('billing').search([])
        with self.assertRaises(AccessError):
            self.model('membership').create({})
        with self.assertRaises(UserError):
            self.a.unlink()

    def test_transfer(self):
        def request(b):
            return self.model('transfer').browse(self.e.action_request_transfer(b.id, 'Timing')['res_id'])
        r = request(self.b)
        self.assertEqual(self.b.occupied, 0)
        with self.assertRaises(AccessError):
            r.with_user(self.users['counselor']).action_approve()
        r.action_reject('Schedule')
        r = request(self.b)
        with patch.object(type(self.e), '_open', side_effect=UserError('failure')), self.assertRaises(UserError):
            r.action_approve()
        self.assertEqual(self.e.batch_id, self.a)
        r.action_approve()
        r.action_approve()
        self.assertEqual(self.e.batch_id, self.b)
        with clock(1):
            request(self.a).action_approve()
        self.assertEqual(self.e.period_ids.batch_id, self.a | self.b)
        self.assertEqual(len(self.e.period_ids), 3)

    def test_progress(self):
        self.lesson(self.a, 0, False)
        self.lesson(self.a, 1)
        self.lesson(self.a, 2)
        test = self.lesson(self.a, 3, True, 50, 42)
        with clock(4):
            self.model('transfer').browse(self.e.action_request_transfer(self.b.id, 'Timing')['res_id']).action_approve()
        self.lesson(self.b, 4, True, 40, 36)
        self.assertIn('86.67%', self.e.progress)
        self.assertIn('80.00%', self.e.progress)
        row = test.result_ids
        with self.assertRaises(UserError):
            row.write({'score': 0})
        row.with_user(self.users['manager']).action_correct('scored', 'Recheck', 0)
        self.assertEqual(self.model('correction').search_count([]), 1)

