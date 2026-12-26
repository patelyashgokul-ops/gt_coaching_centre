from unittest.mock import patch
from psycopg2 import IntegrityError
from odoo.tools import mute_logger

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase
from .common import Centre, clock


class TestCentre(Centre, TransactionCase):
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


    def test_companies(self):
        c = self.env['res.company'].create(dict(name='Remote Centre'))
        c.partner_id.tz = 'America/Chicago'
        user = self.users['manager']
        user.sudo().company_ids = [(4, c.id)]
        model = self.model('course').with_company(c)
        second = model.create(dict(name='Other', code='MAT', company_id=c.id))
        second.action_start()
        with self.assertRaises(UserError), self.cr.savepoint():
            self.model('batch').with_company(c).create(dict(name='Wrong', code='B', company_id=c.id,
                faculty_id=self.users['faculty'].id, start_date='2026-01-01', end_date='2027-01-01',
                course_id=self.course.id))
        with self.assertRaises(AccessError):
            second.with_context(allowed_company_ids=[self.env.company.id]).read(['name'])
        with self.assertRaises(AccessError):
            self.e.with_user(self.env.ref('base.public_user')).read(['name'])
        for role in ('manager','counselor','faculty','finance'):
            work = self.model('work',role).with_context(allowed_company_ids=[self.env.company.id]).search([])
            self.assertEqual(len(work),1)
            work.read()
        self.assertEqual(self.model('work','finance').search([]).unbilled,1)

    def test_guards(self):
        with self.assertRaises(AccessError):
            self.model('course').create(dict(name='Fake',code='Z',state='running'))
        with self.assertRaises(AccessError):
            self.e.with_context(allow_transfer=True).write({'state':'completed'})
        with self.assertRaises(AccessError):
            self.model('membership').create({'enrollment_id':self.e.id})
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self.batch('X',0)
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self.model('course').create(dict(name='Duplicate',code='MAT'))
        with self.assertRaises(AccessError):
            self.model('inquiry','faculty').search([])
        self.assertFalse(self.model('course','other').search([]))
        with self.assertRaises(AccessError):
            self.env['report.gt_coaching_centre.progress'].with_user(self.users['counselor'])._get_report_values(self.e.ids)

    def test_boundary(self):
        s = self.session(self.a, 1)
        r = self.model('transfer').browse(self.e.action_request_transfer(self.b.id, 'Timing')['res_id'])
        with clock(1.5), self.assertRaises(UserError):
            r.action_approve()
        with clock(2):
            r.action_approve()
            s.action_register()
            self.assertEqual(s.attendance_ids.name, 'Meera')
            s.attendance_ids.write({'state':'absent'})
            s.action_complete()
            self.assertIn('0.00%',self.e.progress)
            test = self.model('test').create(dict(name='Final',session_id=s.id,maximum=50))
            test.action_register()
            with self.assertRaises(UserError):
                test.action_publish()
            for value in (float('inf'),float('nan'),-1,51):
                with self.assertRaises(UserError), self.cr.savepoint():
                    test.result_ids.write({'state':'scored','score':value})
            test.result_ids.write({'state':'absent'})
            test.action_publish()
            self.e.invalidate_recordset()
            self.assertIn('Absent',self.e.progress)
            self.assertIn('Marks No data',self.e.progress)
            test.result_ids.action_correct('scored','Check',0)
            self.e.invalidate_recordset()
            self.assertIn('0/50',self.e.progress)

    def test_invoice(self):
        from .finance import chart, prepare, pay
        method = chart(self.env)
        bill = prepare(self)
        with self.assertRaises(AccessError):
            bill.with_user(self.users['manager']).action_prepare_invoice()
        first = bill.action_prepare_invoice()
        self.assertEqual(first,bill.action_prepare_invoice())
        with self.assertRaises(AccessError):
            bill.write({'move_id':False})
        lines = pay(bill,method)
        self.assertEqual(first,bill.action_prepare_invoice())
        bill.action_review()
        task = bill.sudo().task_id
        bill.action_review()
        self.assertEqual(task,bill.sudo().task_id)
        self.assertTrue(task)
        original = lines.matched_credit_ids.ids
        self.model('transfer').browse(self.e.action_request_transfer(self.b.id, 'Timing')['res_id']).action_approve()
        self.assertEqual(original,lines.matched_credit_ids.ids)
        self.assertEqual(bill.overdue,3000)
        with clock(-120):
            bill.invalidate_recordset()
            self.assertEqual(bill.due_today,3000)
        lines[1].remove_move_reconcile()
        bill.invalidate_recordset()
        self.assertEqual(bill.received,4000)
        self.assertEqual(bill.outstanding,8000)
