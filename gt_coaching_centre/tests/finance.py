from odoo import Command


def chart(env):
    c = env.company
    c.country_id = env.ref('base.in')
    c.currency_id = env.ref('base.INR')
    c.partner_id.tz = 'Asia/Kolkata'
    if not c.chart_template:
        env['account.chart.template'].try_loading('generic_coa', c)
    c.currency_id = env.ref('base.INR')
    bank = env['account.journal'].search([('type','=','bank'),('company_id','=',c.id)], limit=1)
    method = bank.inbound_payment_method_line_ids[:1]
    method.payment_account_id = bank.default_account_id
    return method


def prepare(case):
    env = case.env
    service = env['product.product'].create(dict(name='Course fee', type='service', taxes_id=[Command.clear()]))
    term = env['account.payment.term'].create(dict(name='Three installments', line_ids=[
        Command.create(dict(value='fixed',value_amount=4000,nb_days=0)),
        Command.create(dict(value='fixed',value_amount=4000,nb_days=31)),
        Command.create(dict(value='percent',value_amount=100,nb_days=59))]))
    return case.model('billing','finance').create(dict(enrollment_id=case.e.id, product_id=service.id,
        payer_id=case.student.id, price=12000, invoice_date='2027-01-05', term_id=term.id))


def pay(bill, method):
    move = bill.move_id
    move.action_post()
    lines = move.line_ids.filtered(lambda l: l.account_type=='asset_receivable').sorted('date_maturity')
    dates = [(str(l.date_maturity),l.balance) for l in lines]
    assert dates == [('2027-01-05',4000),('2027-02-05',4000),('2027-03-05',4000)], dates
    for l, amount in zip(lines, [4000,1000]):
        payment = bill.env['account.payment'].create(dict(partner_id=bill.payer_id.id, payment_type='inbound',
            partner_type='customer', date=l.date_maturity, amount=amount, journal_id=method.journal_id.id,
            payment_method_line_id=method.id))
        payment.action_post()
        line = payment.move_id.line_ids.filtered(lambda x: x.account_id == l.account_id)
        assert line, payment.state
        (l | line).reconcile()
    bill.invalidate_recordset()
    actual = (bill.received,bill.outstanding,bill.overdue,bill.due_today,bill.future,bill.review)
    assert actual == (5000,7000,3000,0,4000,False), actual
    return lines

