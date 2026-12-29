"""Fictional, demo-only academy. No passwords or invitations."""
from datetime import timedelta

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError


class AcademyDemo(models.Model):
    _inherit = "gt.coaching.settings"

    @api.model
    def _load_academy_demo(self):
        if not self.env.su or not self.env.context.get("install_demo"):
            raise AccessError(self.env._("Load the academy only in demo mode."))
        # Like account's own chart setup, wait for the fully loaded registry.
        # Only queue a flag, never a cursor or an environment from XML loading.
        if not self.env.registry.loaded:
            self.env.registry._gt_coaching_demo_pending = True
            return
        self._create_academy_once()

    def _register_hook(self):
        super()._register_hook()
        registry = self.env.registry
        if registry.loaded and getattr(registry, "_gt_coaching_demo_pending", False):
            del registry._gt_coaching_demo_pending
            self._create_academy_once()

    def _create_academy_once(self):
        if not self.env["res.company"].with_context(active_test=False).search_count([
            ("name", "=", "Golok Career Academy"),
        ]):
            build_academy(self.with_context({}).env)


def build_academy(env, *, company_name="Golok Career Academy"):
    """Create a new isolated company and replay a completed term using business workflows."""
    company = env["res.company"].create({
        "name": company_name, "currency_id": env.ref("base.INR").id,
    })
    company.partner_id.tz = "Asia/Kolkata"
    setup = company.with_company(company).with_context(allowed_company_ids=company.ids).env
    setup["account.chart.template"].try_loading("generic_coa", company)
    company.currency_id = env.ref("base.INR")
    users = {}
    for role, name in {
        "admin": "Nidhi Desai", "manager": "Asha Mehta", "receptionist": "Riya Shah",
        "counselor": "Dev Joshi", "faculty": "Mehul Shah", "second": "Diya Patel",
        "finance": "Kiran Sen", "exam": "Vijay Rao",
    }.items():
        group = "faculty" if role == "second" else role
        groups = [env.ref("base.group_user").id, env.ref("gt_coaching_centre." + group).id]
        if role == "finance":
            groups.append(env.ref("account.group_account_invoice").id)
        users[role] = setup["res.users"].with_context(no_reset_password=True).create({
            "name": name, "login": f"academy.{company.id}.{role}@example.invalid",
            "company_id": company.id, "company_ids": [Command.set(company.ids)],
            "group_ids": [Command.set(groups)], "tz": "Asia/Kolkata",
        })
    staff = company.with_user(users["manager"]).with_context(
        {}, allowed_company_ids=company.ids, tz="Asia/Kolkata").env
    start = (fields.Datetime.now() - timedelta(days=34)).replace(hour=3, minute=0, second=0)
    dates = {"start_date": start.date(), "end_date": start.date() + timedelta(days=180)}
    staff["gt.coaching.session"].create(dict(dates, name="Foundation term", code="FT"))
    category = staff["gt.coaching.category"].create({"name": "Exam preparation", "code": "EXAM"})
    courses = []
    for code, subject in [("GPSC", "General Studies"), ("JEE", "Physics"), ("NEET", "Biology"),
                          ("IELTS", "English"), ("Banking", "Quantitative Aptitude")]:
        topic = staff["gt.coaching.subject"].create({"code": code, "name": subject})
        courses.append(staff["gt.coaching.course"].create({
            "name": code + " Foundation", "code": code, "category_id": category.id,
            "subject_ids": [Command.set(topic.ids)], "duration_months": 6, "standard_fee": 30000,
        }))
    course = courses[0]
    teachers = staff["gt.coaching.faculty"].create([{
        "name": users[key].name, "code": key, "user_id": users[key].id,
        "subject_ids": [Command.set([c.subject_ids.id for c in subset])],
    } for key, subset in (("faculty", courses[:3]), ("second", courses[3:]))])
    rooms = staff["gt.coaching.room"].create([
        {"name": "Room " + code, "code": code, "capacity": 40} for code in ("R1", "R2")
    ])
    staff["gt.coaching.availability"].create([{
        "faculty_id": teacher.id, "start": start, "end": start + timedelta(days=180),
    } for teacher in teachers])
    morning, evening = staff["gt.coaching.batch"].create([
        dict(dates, code=code, name="GPSC " + name, capacity=40, course_id=course.id,
             faculty_ids=[Command.set(teachers[:1].ids)])
        for code, name in (("A", "Morning A"), ("B", "Evening B"))
    ])
    for batch, count in ((morning, 31), (evening, 28)):
        students = staff["coaching.student"].create([
            {"name": f"Scholar {batch.code}{i:02}", "phone": f"555{batch.id}{i:03}"}
            for i in range(1, count + 1)
        ])
        for draft in staff["coaching.admission"].create([{
            "student_id": student.id, "batch_id": batch.id, "course_id": course.id, "agreed_fee": 30000,
        } for student in students]):
            draft._confirm_at(start)

    def seats():
        return morning.occupied, evening.occupied

    counts = [seats()]
    lead = staff["gt.coaching.enquiry"].with_user(users["counselor"]).create({
        "name": "Aryan Patel", "phone": "5550184", "course_id": course.id,
        "source_id": staff["gt.coaching.source"].search([], limit=1).id,
    })
    lead.stage = "interested"
    slot = {"subject_id": course.subject_ids.id, "faculty_id": teachers[0].id, "room_id": rooms[0].id}
    demo = lead.env["gt.coaching.demo"].create(dict(
        slot, enquiry_id=lead.id, start=start, end=start + timedelta(minutes=45)))
    demo.write({"state": "attended", "feedback": "Requested a morning seat."})
    demo.action_handoff()
    reception = staff["gt.coaching.handoff"].with_user(users["receptionist"])
    handoff = reception.search([])
    partner = setup["res.partner"].create({"name": lead.name, "company_id": company.id})
    student = reception.env["coaching.student"].create({
        "name": handoff.name, "phone": handoff.phone, "partner_id": partner.id,
        "guardian_name": "Mira Patel", "guardian_phone": "5550190",
    })
    draft = reception.env["coaching.admission"].with_context(**handoff.action_draft()["context"]).create({
        "student_id": student.id, "batch_id": morning.id, "agreed_fee": 30000,
    })
    admission = draft.with_user(staff.user)
    admission._confirm_at(start + timedelta(hours=1))
    counts.append(seats())
    plan, payment = _collect(setup, admission, users["finance"], partner)
    _term(staff, users, admission, slot, start)

    def history():
        staff.flush_all()
        domain = [("admission_id", "=", admission.id)]
        parts = plan.installment_ids
        move = parts.move_id
        receipt = move._get_reconciled_invoices_partials()[0][0][2].move_id.origin_payment_id
        return (admission.student_id.id, admission.id, plan.id, parts.ids, move.id, receipt.id,
                staff["coaching.attendance"].search(domain, order="id").ids,
                staff["coaching.result"].search(domain, order="id").ids)

    before = history()
    action = admission.action_transfer_dialog()
    wizard = staff[action["res_model"]].browse(action["res_id"])
    wizard.write({"destination_id": evening.id, "reason": "Evening schedule requested by guardian"})
    wizard.action_apply()
    counts.append(seats())
    staff.invalidate_all()
    after = history()
    return admission, counts, before, after, payment


def _collect(setup, admission, accountant, partner):
    company = setup.company
    finance = admission.with_user(accountant).env
    bank = setup["account.journal"].search([("company_id", "=", company.id), ("type", "=", "bank")], limit=1)
    method = bank.inbound_payment_method_line_ids[0]
    method.payment_account_id = setup["account.account"].create({
        "name": "Academy outstanding receipts", "code": "199988", "account_type": "asset_current",
        "reconcile": True, "company_ids": [Command.set(company.ids)],
    })
    income = setup["account.account"].search([
        ("company_ids", "in", company.ids), ("account_type", "=", "income"),
    ], limit=1)
    product = setup["product.product"].create({
        "name": "GPSC tuition", "type": "service", "company_id": company.id, "taxes_id": [Command.clear()],
    })
    structure = finance["coaching.fee.structure"].create({
        "name": "Academy tuition", "product_id": product.id, "account_id": income.id, "tax_policy": "none",
    })
    today = fields.Date.today()
    plan = admission.env["coaching.fee.plan"].create({
        "admission_id": admission.id, "partner_id": partner.id, "structure_id": structure.id,
        "course_fee": 30000, "count": 3, "first_due": today,
    })
    plan.action_approve()
    plan = plan.with_user(accountant)
    plan.action_schedule()
    first = plan.installment_ids[0]
    first.action_invoice()
    move = first.move_id
    move.action_post()
    payment = finance["account.payment.register"].with_context(
        active_model="account.move", active_ids=move.ids,
    ).create({"journal_id": bank.id, "payment_method_line_id": method.id,
              "payment_date": today, "amount": 10000})._create_payments()
    return plan, payment


def _term(staff, users, admission, slot, start):
    teacher = users["faculty"]
    batch = admission.batch_id
    lesson = dict(slot, batch_id=batch.id, course_id=batch.course_id.id)
    for day in range(1, 26):
        when = start + timedelta(days=day)
        booking = staff["gt.coaching.booking"].create(dict(lesson, start=when, end=when + timedelta(hours=1)))
        action = booking.with_user(teacher).action_attendance()
        register = staff[action["res_model"]].with_user(teacher).browse(action["res_id"])
        register.action_fill("present")
        if day > 22:
            register.line_ids.filtered(lambda line: line.reference == admission.name).mark = (
                "late" if day == 23 else "absent")
        register.action_confirm()
    exams = staff["coaching.exam"].with_user(users["exam"])
    kind = exams.env["coaching.test.type"].create({"name": "Unit test", "code": "UT"})
    lesson.pop("room_id")
    for number, (mark, maximum) in enumerate(((64, 100), (36, 50), (43, 50)), 1):
        exam = exams.create(dict(lesson, name=f"GPSC unit {number}", type_id=kind.id,
                                 start=start + timedelta(days=25 + number), maximum=maximum,
                                 threshold=maximum * 0.4))
        exam.action_conduct()
        results = exam.result_ids.with_user(teacher)
        results.write({"entry": str(maximum // 2)})
        results.filtered(lambda line: line.reference == admission.name).entry = str(mark)
        exam.action_review()
        exam.action_publish()

