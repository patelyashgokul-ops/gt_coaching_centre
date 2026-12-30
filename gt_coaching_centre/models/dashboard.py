from datetime import date, datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class FeePlan(models.Model):
    _inherit = "coaching.fee.plan"

    # Finance can filter its own plans without permission to read admission records.
    course_id = fields.Many2one(related="admission_id.course_id", store=True, index=True)
    batch_id = fields.Many2one(related="admission_id.batch_id", store=True, index=True,
                               groups="gt_coaching_centre.manager,gt_coaching_centre.receptionist,"
                                      "gt_coaching_centre.faculty,gt_coaching_centre.exam")


class Dashboard(models.AbstractModel):
    _name = "coaching.dashboard"
    _description = "Coaching centre dashboard"

    @api.model
    def snapshot(self, filters=None):
        filters = {} if filters is None else filters
        keys = {"company", "course", "batch", "session", "start", "end"}
        if not isinstance(filters, dict) or filters.keys() - keys:
            raise ValidationError(self.env._("Invalid dashboard filters."))
        roles = {role for role in ("manager", "receptionist", "faculty", "exam", "finance", "counselor")
                 if self.env.user.has_group("gt_coaching_centre." + role)}
        if not roles:
            raise AccessError(self.env._("A coaching role is required."))
        manager = "manager" in roles
        intake = manager or "receptionist" in roles
        teaching = manager or "faculty" in roles
        testing = teaching or "exam" in roles
        now = fields.Datetime.now()
        companies = self.env.companies

        def choices(records):
            return [{"id": row.id, "name": row.name} for row in records]

        def selected(key, records, default=None):
            value = filters.get(key)
            if value is None or value is False:
                return default
            if type(value) is not int or value not in records.ids:
                raise ValidationError(self.env._("Choose an available company, session, course and batch."))
            return records.browse(value)

        company = selected("company", companies, self.env.company)
        zone = pytz.timezone(company.partner_id.tz or "UTC")
        today = pytz.UTC.localize(now).astimezone(zone).date()
        env = self.with_company(company).with_context(tz=zone.zone, allowed_company_ids=company.ids).env
        base = [("company_id", "=", company.id)]
        courses = env["gt.coaching.course"].search_fetch(base, ["name"])
        course = selected("course", courses)
        sessions = env["gt.coaching.session"].search_fetch(base, ["name", "start_date", "end_date"])
        session = selected("session", sessions)
        batch_domain = base + ([("course_id", "=", course.id)] if course else [])
        batches = env["gt.coaching.batch"]
        if intake or testing:
            batches = batches.search_fetch(batch_domain, ["name", "start_date", "end_date", "capacity"])
        batch = selected("batch", batches)

        def parse(key, default):
            value = filters.get(key)
            if value is None or value == "":
                return default
            try:
                day = date.fromisoformat(value)
                if value == day.isoformat() and 1 < day.year < 9999:
                    return day
            except (TypeError, ValueError):
                pass
            raise ValidationError(env._("Choose a valid date."))

        first = parse("start", session.start_date if session else today.replace(day=1) - relativedelta(months=5))
        last = parse("end", session.end_date if session else today)
        if (first.year > 9988 or last.year > 9998 or first > last or (session and (first < session.start_date or last > session.end_date))
                or last > first + relativedelta(years=10)):
            raise ValidationError(env._("Select an ordered period within the session, up to ten years."))

        def midnight(day):
            local = zone.localize(datetime.combine(day, time.min))
            return fields.Datetime.to_string(local.astimezone(pytz.UTC))

        def period(field, start, end):
            return [(field, ">=", midnight(start)), (field, "<", midnight(end + timedelta(days=1)))]

        def scope(prefix=""):
            domain = base.copy()
            if course:
                domain.append((prefix + "course_id", "=", course.id))
            if batch:
                domain.append((prefix + "batch_id", "=", batch.id))
            return domain

        cards = []
        result = {
            "companies": choices(companies), "courses": choices(courses), "batches": choices(batches),
            "sessions": choices(sessions), "can_batch": bool(intake or testing),
            "filters": {"company": company.id, "session": session.id if session else False,
                        "course": course.id if course else False, "batch": batch.id if batch else False,
                        "start": first.isoformat(), "end": last.isoformat()},
            "today": today.isoformat(), "timezone": zone.zone, "cards": cards,
            "has_period": intake or teaching,
        }

        def action(title, model, domain, view=None, form=True):
            views = [(env.ref("gt_coaching_centre." + view).id if view else False, "list")]
            if form:
                views.append((False, "form"))
            return {"type": "ir.actions.act_window", "name": title, "res_model": model,
                    "domain": domain, "views": views, "context": {"tz": zone.zone}}

        def card(key, title, model, domain, icon, value=None, view=None, form=True, hint=""):
            if value is None:
                value = env[model].search_count(domain)
            cards.append({"key": key, "title": title, "icon": icon, "value": value, "hint": hint,
                          "action": action(title, model, domain, view, form)})

        if intake:
            active = scope() + [("state", "=", "active")]
            card("students", env._("Active students"), "coaching.student",
                 base + [("admission_ids", "any", active)], "users", hint=env._("Distinct students"))
            card("admissions", env._("Active admissions"), "coaching.admission", active, "graduation-cap")
            dates = scope() + period("confirmed_at", first, last)
            counts = env["coaching.admission"]._read_group(dates, ["confirmed_at:month"], ["__count"])
            totals = {dt.strftime("%Y-%m"): n for dt, n in counts}
            trend = []
            month = first.replace(day=1)
            while month <= last:
                key = month.strftime("%Y-%m")
                following = month + relativedelta(months=1)
                domain = scope() + period("confirmed_at", max(first, month), min(last, following - timedelta(days=1)))
                trend.append({"month": key, "value": totals.get(key, 0),
                              "action": action(env._("Confirmed admissions"), "coaching.admission", domain)})
                month = following
            result["trend"] = trend
            result["trend_total"] = sum(totals.values())
            result["peak"] = max([1, *totals.values()])

        if intake or teaching:
            current = batch_domain + [("start_date", "<=", today.isoformat()), ("end_date", ">=", today.isoformat())]
            if batch:
                current.append(("id", "=", batch.id))
            # Reuse the access-checked choices and their prefetched dates.
            running = (batch or batches).filtered(lambda row: row.start_date <= today <= row.end_date)
            card("batches", env._("Active batches"), running._name, current, "th-large", len(running))
            card("seats", env._("Free seats"), running._name, current, "ticket", sum(running.mapped("available")),
                 "analysis_occupancy_list", False, env._("Across active batches"))

        # Leads and demo reservations are course-level. They have no assigned batch.
        if (manager or "counselor" in roles) and not batch:
            leads = scope() + [("stage", "not in", ["lost", "converted"])]
            card("leads", env._("Open enquiries"), "gt.coaching.enquiry", leads, "comments")
            card("due", env._("Due follow-ups"), "gt.coaching.enquiry",
                 leads + [("followup_at", "!=", False), ("followup_at", "<=", fields.Datetime.to_string(now))],
                 "phone")
            card("demos", env._("Upcoming demos"), "gt.coaching.demo",
                 scope("enquiry_id.") + [("state", "=", "scheduled"), ("start", ">=", fields.Datetime.to_string(now))],
                 "calendar")

        if teaching:
            classes = scope() + [("kind", "=", "class"), ("state", "=", "scheduled")] + period("start", today, today)
            card("classes", env._("Today's sessions"), "gt.coaching.booking", classes, "clock-o")
            records = scope("register_id.booking_id.") + period("start", first, last) + [
                ("register_id.state", "=", "confirmed"), ("register_id.booking_id.state", "=", "scheduled"),
                ("mark", "in", ["present", "late", "absent"]),
            ]
            marks = dict(env["coaching.attendance"]._read_group(records, ["mark"], ["__count"]))
            attended = marks.get("present", 0) + marks.get("late", 0)
            total = sum(marks.values())
            result["attendance"] = {
                "value": f"{100 * attended / total:.2f}%" if total else env._("N/A"),
                "attended": attended, "total": total,
                "action": action(env._("Counted attendance"), "coaching.attendance", records,
                                 "analysis_attendance_list", False),
            }

        if testing:
            card("tests", env._("Upcoming tests"), "coaching.exam",
                 scope() + [("state", "=", "scheduled"), ("start", ">=", fields.Datetime.to_string(now))],
                 "pencil")
            card("marking", env._("Awaiting review"), "coaching.exam",
                 scope() + [("state", "=", "conducted")], "check-square-o")

        if manager or "finance" in roles:
            lines = env["coaching.installment"].search(scope("plan_id."))
            result["finance"] = []
            for name, title in (("received", env._("Collected")), ("outstanding", env._("Outstanding")),
                                ("overdue", env._("Overdue"))):
                included = lines.filtered(lambda line: line[name] > 0)
                result["finance"].append({
                    "key": name, "title": title, "value": company.currency_id.round(sum(included.mapped(name))),
                    "currency": company.currency_id.name, "digits": company.currency_id.decimal_places,
                    "action": action(title, lines._name, base + [("id", "in", included.ids)],
                                     "analysis_fees_list", False),
                })
        return result
