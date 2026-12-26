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
        self.env['gt.coaching.billing']._cron_review()
        self.env['gt.coaching.billing']._cron_review()
        self.assertEqual(task,bill.sudo().task_id)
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
    def test_draft_tax_and_credit(self):
        from .finance import chart, prepare
        chart(self.env)
        bill = prepare(self)
        tax = self.env['account.tax'].create(dict(name='Service test', amount=7.25,
            type_tax_use='sale', amount_type='percent', price_include_override='tax_excluded'))
        bill.product_id.sudo().taxes_id = tax
        bill.price = 12000.11
        bill.action_prepare_invoice()
        move = bill.move_id
        self.assertEqual(move.amount_total, 12870.12)
        bill.price = 12000
        with self.assertRaises(UserError), self.cr.savepoint():
            move.action_post()
        bill.action_refresh()
        self.assertEqual(move.amount_total,12870)
        move.action_post()
        with self.assertRaises(UserError), self.cr.savepoint():
            move.write({'partner_id':self.env.company.partner_id.id})
        refund = move._reverse_moves(cancel=True)
        self.assertFalse(refund._coaching_bills())
        bill.invalidate_recordset()
        self.assertEqual(bill.received,0)
        self.assertEqual(bill.other,12870)
        self.assertEqual(bill.outstanding,0)
        self.assertEqual(bill.move_id,move)
        self.assertTrue(bill.review)

    def test_cancel_and_attachment(self):
        from .finance import chart, prepare
        chart(self.env)
        bill = prepare(self)
        bill.action_prepare_invoice()
        move = bill.move_id
        copy = move.copy()
        self.assertFalse(copy._coaching_bills())
        copy.unlink()
        move.button_cancel()
        self.assertEqual(bill.status,'cancel')
        self.assertTrue(bill.review)
        self.assertEqual(bill.action_prepare_invoice()['res_id'],move.id)
        att = bill.env['ir.attachment'].create(dict(name='Review',res_model=bill._name,res_id=bill.id,raw=b'fixture'))
        with self.assertRaises(AccessError):
            att.with_user(self.users['manager']).read(['raw'])
        with self.assertRaises(UserError):
            bill.with_user(self.users['faculty']).export_data(['price'])

    def test_overpayment(self):
        from .finance import chart, prepare
        method = chart(self.env)
        bill = prepare(self)
        bill.action_prepare_invoice()
        move = bill.move_id
        move.action_post()
        payment = bill.env['account.payment'].create(dict(partner_id=bill.payer_id.id,
            payment_type='inbound',partner_type='customer',amount=13000,date='2027-02-01',
            journal_id=method.journal_id.id,payment_method_line_id=method.id))
        payment.action_post()
        self.assertEqual(bill.received,0)
        lines = (move | payment.move_id).line_ids.filtered(lambda l:l.account_type=='asset_receivable')
        lines.reconcile()
        bill.invalidate_recordset()
        self.assertEqual(bill.received,12000)
        self.assertEqual(bill.outstanding,0)
        lines.remove_move_reconcile()
        payment.action_cancel()
        bill.invalidate_recordset()
        self.assertEqual(bill.outstanding,12000)
        self.assertEqual(bill.received,0)

    def test_guests_and_full_target(self):
        self.guest = self.session(self.b,1)
        inquiry = self.inquiry()
        d = self.book(inquiry)
        d.action_cancel()
        d = self.book(inquiry)
        with clock(2):
            self.guest.action_complete()
            d.action_attended()
            with self.assertRaises(UserError):
                d.action_enroll(self.b.id)
        r = self.model('transfer').browse(self.e.action_request_transfer(self.b.id,'Timing')['res_id'])
        with self.assertRaises(UserError):
            self.e.action_complete()
        with self.assertRaises(UserError):
            self.e.action_request_transfer(self.b.id,'Again')
        with self.assertRaises(UserError):
            r.action_reject(' ')
        with self.assertRaises(AccessError):
            r.write({'state':'approved'})
        with self.assertRaises(AccessError):
            self.e.period_ids.write({'end':'2027-02-10 10:00:00'})
        self.b.action_close()
        with self.assertRaises(UserError):
            r.action_approve()
        r.action_reject('Closed')
        self.e.action_complete()
        self.assertFalse(self.a.occupied)
        self.assertFalse(self.e.batch_id)



    def test_mixed_payment_review(self):
        from .finance import chart, prepare
        method = chart(self.env)
        bill = prepare(self)
        bill.action_prepare_invoice()
        move = bill.move_id
        move.action_post()
        payment = bill.env['account.payment'].create(dict(partner_id=bill.payer_id.id,
            payment_type='inbound',partner_type='customer',amount=11900,date='2027-02-01',
            journal_id=method.journal_id.id,payment_method_line_id=method.id,
            write_off_line_vals=[dict(name='Allowance',balance=100,amount_currency=100,
            currency_id=bill.currency_id.id,account_id=move.invoice_line_ids.account_id.id,partner_id=bill.payer_id.id)]))
        payment.action_post()
        lines = (move | payment.move_id).line_ids.filtered(lambda l:l.account_type=='asset_receivable')
        lines.reconcile()
        bill.invalidate_recordset()
        self.assertEqual(bill.outstanding,0)
        self.assertTrue(bill.review)
        self.assertEqual(bill.received,0)

    def test_combined_and_restricted(self):
        teacher = self.users['faculty']
        teacher.sudo().group_ids = [(4,self.env.ref('gt_coaching_centre.counselor').id)]
        self.assertTrue(self.e.with_user(teacher).has_access('read'))
        self.assertFalse(self.model('billing','faculty').has_access('read'))
        with self.assertRaises(AccessError):
            self.e.with_user(teacher).action_progress()
        with self.assertRaises(AccessError):
            self.e.with_user(self.env.ref('base.public_user')).action_request_transfer(self.b.id,'Fake')
        with self.assertRaises(AccessError):
            self.model('inquiry','other')._read_group([],[],['__count'])
        with self.assertRaises(AccessError):
            self.model('billing','counselor').name_search('')
        with self.assertRaises(AccessError):
            self.model('enrollment','counselor').browse(self.e.id).read(['progress'])
        s = self.session(self.a, 2)
        with self.assertRaises(UserError):
            s.with_user(teacher).action_register()
        with self.assertRaises(AccessError):
            s.with_user(self.users['other']).action_register()
        with self.assertRaises(AccessError):
            s.write({'attendance_ids':[(0,0,{'state':'present'})]})

    def test_rollback_and_forgery(self):
        test = self.lesson(self.a,0,True,50,42)
        row = test.result_ids.with_user(self.users['manager'])
        correction = self.model('correction')
        with patch.object(type(correction),'_insert',side_effect=UserError('Failure')), self.assertRaises(UserError):
            row.action_correct('scored','Recheck',40)
        self.assertEqual(row.score,42)
        self.assertFalse(correction.search([]))
        with self.assertRaises(AccessError):
            correction.create({'new':'Forged'})
        with self.assertRaises(AccessError):
            test.result_ids.action_correct('absent','Recheck')
        with self.assertRaises(UserError):
            row.action_correct('scored',' ',12)
        with self.assertRaises(AccessError):
            self.model('transfer').with_context(default_state='approved').create({'reason':'fake'})
        with self.assertRaises(AccessError):
            self.model('session').create({'state':'completed'})
        with self.assertRaises(AccessError):
            self.model('attendance','faculty').create({'state':'present'})
        self.assertFalse(self.model('result','other').search([]))

    def test_programme_limits(self):
        course=self.model('course').create(dict(name='Other course',code='OTH'))
        course.action_start()
        self.course=course
        wrong=self.batch('D',5)
        with self.assertRaises(UserError):
            self.e.action_request_transfer(wrong.id,'Wrong')
        with self.assertRaises(UserError):
            self.e.action_request_transfer(self.a.id,'Same')
        with self.assertRaises(UserError):
            self.e.action_request_transfer(self.b.id,'')
        with self.assertRaises(UserError):
            self.a.write({'active':False})
        with self.assertRaises(UserError):
            self.a.write({'start_date':'2027-01-01'})
        with self.assertRaises(UserError),self.cr.savepoint():
            self.session(self.b,-1)
        with self.assertRaises(UserError),self.cr.savepoint():
            self.model('session').create(dict(name='Invalid',batch_id=self.b.id,
                starts_at='2027-02-10 12:00:00',ends_at='2027-02-10 12:00:00'))
        with self.assertRaises(UserError),self.cr.savepoint():
            self.a.action_close()


    def test_no_show_and_stale(self):
        self.guest = self.session(self.b, 1)
        inquiry = self.inquiry()
        booking = self.book(inquiry)
        with clock(2):
            self.guest.action_complete()
            booking.action_no_show()
            self.guest = self.session(self.b, 3)
            second = self.book(inquiry)
            self.assertEqual(booking.state, 'no_show')
            self.assertEqual(second.state, 'booked')
            self.assertEqual(len(inquiry.demo_ids), 2)
            self.assertFalse(self.b.occupied)
            self.assertFalse(self.env['gt.coaching.billing'].search([]))
        request = self.model('transfer').browse(self.e.action_request_transfer(self.b.id,'Change')['res_id'])
        # Simulate a stale source inside a rolled-back test transaction only.
        with self.assertRaisesRegex(UserError, 'source has changed'), self.cr.savepoint():
            self.e._cut(self.e.admitted.replace(minute=5))
            self.e._open(self.a,self.e.admitted.replace(minute=5))
            request.action_approve()
        self.assertEqual(self.e._period(),request.source_id)
        self.assertEqual(request.state,'pending')
        with self.assertRaises(AccessError):
            request.write({'price':100})
        with self.assertRaises(UserError):
            request.unlink()

    def test_public_portal_and_finance(self):
        from odoo.tests.common import new_test_user
        portal = new_test_user(self.env,login='centre_external',groups='base.group_portal',
                               context={'no_reset_password':True})
        restricted = new_test_user(self.env,login='centre_unlicensed',groups='base.group_user,gt_coaching_centre.finance',
                                   context={'no_reset_password':True})
        for u in (portal, self.env.ref('base.public_user')):
            for m in ('inquiry','batch','session','attendance','result','enrollment','billing','transfer','work'):
                with self.assertRaises(AccessError):
                    self.env['gt.coaching.'+m].with_user(u).search([])
            with self.assertRaises(AccessError):
                self.e.with_user(u).action_progress()
        self.assertFalse(self.e.with_user(restricted).has_access('read'))
        with self.assertRaises(AccessError):
            self.e.with_user(restricted).action_billing()
        with self.assertRaises(AccessError):
            self.model('inquiry','other').with_context(allowed_company_ids=[self.env.company.id],sudo=True).search([])
        with self.assertRaises(AccessError):
            self.model('enrollment','counselor').browse(self.e.id).read(['billing_ids'])

    def test_shared_payer_isolation(self):
        from .finance import chart, prepare
        chart(self.env)
        a = self.env.company
        c = self.env['res.company'].create(dict(name='US Campus', currency_id=self.env.ref('base.USD').id))
        c.partner_id.tz='America/Chicago'
        self.assertNotEqual(c.currency_id,a.currency_id)
        for user in self.users.values():
            user.sudo().company_ids=[(4,c.id)]
        original=self.e
        payer=self.student
        bill=prepare(self)
        bill.action_prepare_invoice()
        self.env=self.env(context=dict(self.env.context,allowed_company_ids=[c.id,a.id]))
        self.course=self.model('course').create(dict(name='Local mathematics',code='MAT'))
        self.course.action_start()
        b=self.batch('A',5)
        self.student=self.env['res.partner'].create({'name':'Sibling'})
        with clock(-5):
            self.guest=self.session(b,-3)
            demo=self.book(self.inquiry())
        with clock(-2):
            self.guest.action_complete()
            demo.action_attended()
            self.e=self.model('enrollment').browse(demo.action_enroll(b.id)['res_id'])
        self.assertEqual(self.e.company_id,c)
        self.student=payer
        other=prepare(self)
        self.assertEqual(other.payer_id,bill.payer_id)
        self.assertNotEqual(other.currency_id,bill.currency_id)
        self.assertEqual(len(self.model('work','finance').search([])),2)
        self.assertEqual(self.model('work','finance').with_context(allowed_company_ids=[a.id]).search([]).unbilled,0)
        self.assertEqual(self.model('work','finance').with_context(allowed_company_ids=[c.id]).search([]).unbilled,1)
        with self.assertRaises(UserError):
            original.with_context(allowed_company_ids=[a.id,c.id]).action_request_transfer(b.id,'Invalid')
        for allowed in ([a.id],[c.id]):
            model=self.env['report.gt_coaching_centre.progress'].with_user(self.users['manager']).with_context(allowed_company_ids=allowed)
            with self.assertRaises(AccessError):
                model._get_report_values([original.id,self.e.id])
            self.assertEqual(self.model('billing','finance').with_context(allowed_company_ids=allowed).search_count([]),1)
        with self.assertRaises(UserError):
            self.model('course').create([dict(company_id=x.id,name='Multi',code='MIX') for x in (a,c)])
        self.assertFalse(self.model('course').search([('code','=','MIX')]))

    def test_owner_recovery(self):
        from .finance import chart, prepare, pay
        from odoo.tests.common import new_test_user
        method=chart(self.env)
        bill=prepare(self)
        bill.action_prepare_invoice()
        pay(bill,method)
        bill.action_review()
        new=new_test_user(self.env,login='centre_newowner',groups='base.group_user,gt_coaching_centre.finance,account.group_account_invoice',
                          context={'no_reset_password':True})
        self.users['finance'].sudo().active=False
        with self.assertLogs('odoo.addons.gt_coaching_centre.models.billing',level='WARNING'):
            self.env['gt.coaching.billing']._cron_review()
        bill=bill.with_user(new)
        bill.write({'owner_id':new.id})
        self.env['gt.coaching.billing']._cron_review()
        self.assertEqual(bill.sudo().task_id.user_id,new)
        self.assertEqual(bill.move_id.amount_residual,7000)
        with self.assertRaises(UserError):
            bill.write({'price':11000})



    def test_bounded_review(self):
        from .finance import chart, prepare
        chart(self.env)
        first=prepare(self)
        term=first.term_id
        service=first.product_id
        queue=self.model('billing','finance')
        invoices=[]
        self.guest=self.session(self.b,1)
        attempts=[]
        self.a.capacity=110
        for i in range(100):
            self.student=self.env['res.partner'].create(dict(name='Queue fixture %d'%i))
            attempts.append(self.book(self.inquiry()))
        with clock(2):
            self.guest.action_complete()
            for demo in attempts:
                demo.action_attended()
                invoices.append(dict(enrollment_id=demo.action_enroll(self.a.id)['res_id'],
                    product_id=service.id,payer_id=first.payer_id.id,price=12000,
                    invoice_date='2027-01-05',term_id=term.id))
            cases=queue.create(invoices)
            config=self.env['ir.config_parameter'].sudo()
            key='gt_coaching_centre.review_cursor'
            config.set_int(key,0)
            queue._cron_review()
            self.assertEqual(config.get_int(key),cases[-2].id)
            queue._cron_review()
            self.assertEqual(config.get_int(key),0)
            self.assertFalse(cases.sudo().task_id)
            self.assertEqual(self.model('work','finance').search([]).unbilled,101)

    def test_time_window_and_atomic_admission(self):
        with mute_logger('odoo.sql_db'), self.assertRaises(IntegrityError), self.cr.savepoint():
            self.model('batch').create(dict(name='Bad dates',code='BAD',course_id=self.course.id,
                faculty_id=self.users['faculty'].id,start_date='2027-02-11',end_date='2027-02-10'))
        with self.assertRaises(UserError), self.cr.savepoint():
            self.session(self.a,24*365*6)
        self.guest=self.session(self.b,1)
        self.student=self.env['res.partner'].create(dict(name='Test student'))
        demo=self.book(self.inquiry())
        with clock(2):
            self.guest.action_complete()
            demo.action_attended()
            with patch.object(type(self.e),'_open',side_effect=UserError('Rollback')), self.assertRaises(UserError), self.cr.savepoint():
                demo.action_enroll(self.a.id)
            self.assertFalse(self.model('enrollment').search([('demo_id','=',demo.id)]))
            self.assertEqual(demo.inquiry_id.state,'attended')
            demo.action_enroll(self.a.id)
            with self.assertRaises(UserError), self.cr.savepoint():
                self.a.write({'capacity':1})
            self.assertEqual(self.a.occupied,2)

    def test_finance_rollback_and_permissions(self):
        from .finance import chart, prepare
        chart(self.env)
        bill=prepare(self)
        moves=bill.env['account.move']
        count=moves.search_count([])
        with patch.object(type(bill),'_verify',side_effect=UserError('Test rollback')), self.assertRaises(UserError):
            bill.action_prepare_invoice()
        self.assertFalse(bill.move_id)
        self.assertEqual(moves.search_count([]),count)
        bill.action_prepare_invoice()
        self.assertEqual(moves.search_count([]),count+1)
        with self.assertRaises(AccessError):
            bill.with_user(self.users['manager']).with_context(allow_invoice=True).action_refresh()
        with self.assertRaises(AccessError):
            self.model('billing','finance').create({'move_id':bill.move_id.id})
        with self.assertRaises(AccessError):
            bill.with_user(self.users['faculty']).read(['received'])
        with self.assertRaises(AccessError):
            self.model('billing','counselor')._read_group([],[],['__count'])
        for role in ('manager','faculty','counselor'):
            with self.assertRaises(AccessError):
                self.model('work',role).search([]).with_context(queue='overdue').action_open()

