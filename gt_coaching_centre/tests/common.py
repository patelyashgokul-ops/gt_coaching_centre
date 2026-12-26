from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import new_test_user

T = datetime(2027, 2, 10, 10)


def clock(hours):
    return patch.object(fields.Datetime, 'now', return_value=T + timedelta(hours=hours))


class Centre:
    def setup_centre(self):
        self.users = {}
        for r in ('manager', 'faculty', 'counselor', 'finance', 'other'):
            groups = 'base.group_user,gt_coaching_centre.' + ('faculty' if r == 'other' else r)
            if r == 'finance':
                groups += ',account.group_account_invoice'
            self.users[r] = new_test_user(self.env, context=dict(no_reset_password=True), login='centre_' + r, name='Centre ' + r.title(),
                groups=groups, company_id=self.env.company.id, company_ids=[(6, 0, [self.env.company.id])])
        self.course = self.model('course').create(dict(name='Mathematics', code='MAT'))
        self.course.action_start()
        self.a = self.batch('A', 20)
        self.b = self.batch('B', 18)
        self.student = self.env['res.partner'].create({'name': 'Meera'})
        with clock(-5):
            self.guest = self.session(self.a, -4)
            self.i = self.inquiry()
            self.demo = self.book(self.i)
        with clock(-2):
            self.guest.action_complete()
            self.demo.action_attended()
            self.e = self.model('enrollment').browse(self.demo.action_enroll(self.a.id)['res_id'])

    def model(self, name, role='manager'):
        return self.env['gt.coaching.' + name].with_user(self.users[role])

    def batch(self, code, n):
        b = self.model('batch').create(dict(name='Batch ' + code, code=code, course_id=self.course.id,
            faculty_id=self.users['faculty'].id, capacity=n, start_date='2020-01-01', end_date='2030-12-31'))
        b.action_start()
        return b

    def session(self, b, h):
        return self.model('session').create(dict(name='Lesson ' + str(h), batch_id=b.id,
            starts_at=T+timedelta(hours=h), ends_at=T+timedelta(hours=h+1)))

    def inquiry(self):
        return self.model('inquiry', 'counselor').create(dict(name='Meera', student_id=self.student.id,
            contact='(555) 10-00', source='Walk-in', course_id=self.course.id))

    def book(self, i):
        return self.model('demo', 'counselor').create(dict(inquiry_id=i.id, session_id=self.guest.id))

    def lesson(self, b, h, present=True, maximum=None, score=None):
        with clock(h-1):
            s = self.session(b, h).with_user(self.users['faculty'])
        with clock(h+1):
            s.action_register()
            s.attendance_ids.write({'state': 'present' if present else 'absent'})
            s.action_complete()
            if maximum:
                test = self.model('test', 'faculty').create(dict(name='Quiz ' + str(h), session_id=s.id, maximum=maximum))
                test.action_register()
                test.result_ids.write({'state': 'scored', 'score': score})
                test.action_publish()
                return test
            return s


