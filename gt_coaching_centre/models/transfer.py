from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class Admission(models.Model):
    _inherit = "coaching.admission"

    transfer_ids = fields.One2many("coaching.transfer", "admission_id", readonly=True, copy=False,
                                    groups="gt_coaching_centre.manager")

    def _transfer_period(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("gt_coaching_centre.manager"):
            raise AccessError(self.env._("Only a Centre Manager can transfer an admission."))
        period = self.membership_ids.filtered(lambda m: not m.end)
        if (self.state != "active" or len(period) != 1 or period.batch_id != self.batch_id
                or period.student_id != self.student_id):
            raise ValidationError(self.env._("Choose an active admission with one matching open membership."))
        return period

    def action_transfer_dialog(self):
        period = self._transfer_period()
        wizard = self.env["coaching.transfer.wizard"].with_context(
            {}, allowed_company_ids=self.env.companies.ids
        ).create({"admission_id": self.id, "source_id": period.id})
        return {"type": "ir.actions.act_window", "name": self.env._("Transfer Batch"),
                "res_model": wizard._name, "res_id": wizard.id, "views": [(False, "form")], "target": "new"}


class TransferWizard(models.TransientModel):
    _name = "coaching.transfer.wizard"
    _inherit = "coaching.report.export"
    _description = "Transfer an active admission"

    admission_id = fields.Many2one("coaching.admission", required=True, readonly=True)
    source_id = fields.Many2one("gt.coaching.membership", required=True, readonly=True)
    source_batch_id = fields.Many2one(related="source_id.batch_id")
    opened_at = fields.Datetime(readonly=True, required=True)
    candidates = fields.Many2many("gt.coaching.batch", compute="_candidates")
    destination_id = fields.Many2one("gt.coaching.batch", string="Destination batch")
    effective_at = fields.Datetime(string="Effective time", help="Leave blank to use the confirmation time.")
    reason = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([dict(v, opened_at=fields.Datetime.now()) for v in vals_list])

    def write(self, vals):
        if vals.keys() - {"destination_id", "effective_at", "reason"}:
            raise ValidationError(self.env._("Reopen the transfer wizard to change the source."))
        return super().write(vals)

    @api.constrains("source_id", "admission_id", "destination_id")
    def _check_links(self):
        for wizard in self:
            wizard.admission_id.check_access("read")
            wizard.source_id.check_access("read")
            if wizard.source_id.admission_id != wizard.admission_id:
                raise ValidationError(self.env._("Select the membership for this admission."))
            if wizard.destination_id:
                wizard.destination_id.check_access("read")
                if wizard.destination_id.company_id != wizard.admission_id.company_id:
                    raise AccessError(self.env._("Transfers are limited to the admission company."))

    @api.depends("admission_id", "source_id")
    def _candidates(self):
        now = fields.Datetime.now()
        for wizard in self:
            admission = wizard.admission_id
            wizard.candidates = self.env["gt.coaching.batch"].search([
                ("company_id", "=", admission.company_id.id), ("active", "=", True),
                ("course_id", "=", admission.course_id.id), ("id", "!=", wizard.source_batch_id.id),
            ]).filtered(lambda batch: batch.available > 0 and batch._covers(now))

    def action_apply(self):
        self.ensure_one()
        self.check_access("write")
        # Keep this operation atomic even for callers that catch a business error.
        with self.env.cr.savepoint():
            self._apply_locked()
        return {"type": "ir.actions.act_window_close"}

    def _apply_locked(self):
        admission = self.admission_id
        admission._manager_lock()
        self.lock_for_update()
        admission.lock_for_update()
        old = admission._transfer_period()
        if old != self.source_id:
            raise ValidationError(self.env._("This membership has already changed. Reopen the admission."))
        target, source = self.destination_id, old.batch_id
        reason = (self.reason or "").strip()
        if not target or target == source or not reason:
            raise ValidationError(self.env._("Choose a different batch and enter a transfer reason."))
        batches = source | target
        batches.check_access("read")
        for batch in batches.sorted("id"):
            batch.lock_for_update()
        old.lock_for_update()

        now = fields.Datetime.now()
        when = self.effective_at or now
        if when < max(self.opened_at, old.start) or when > now:
            raise ValidationError(self.env._("Use a time between opening this wizard and confirming the transfer."))
        if not (target.active and target.course_id == admission.course_id and admission.course_id.active
                and target.company_id == admission.company_id and target._covers(when) and target._covers(now)):
            raise ValidationError(self.env._("Choose an active batch for this course, company and date."))

        periods = self.env["gt.coaching.membership"].sudo().with_context({})
        # A departure after the requested instant could mask a previously full batch.
        if periods.search_count([("batch_id", "=", target.id), ("end", ">", when)], limit=1):
            raise ValidationError(self.env._("Seats changed during this interval. Use the confirmation time."))
        occupied = periods.search_count([("batch_id", "=", target.id), ("end", "=", False)])
        if occupied >= target.capacity:
            raise ValidationError(self.env._("No seats remain in the destination batch."))
        boundary = [("batch_id", "in", batches.ids), ("start", ">=", when)]
        if (self.env["coaching.register"].sudo().search_count(boundary, limit=1)
                or self.env["coaching.exam"].sudo().search_count(boundary + [("state", "!=", "scheduled")], limit=1)):
            raise ValidationError(self.env._("A roster is already frozen at that time. Transfer after its start."))

        old.sudo().write({"end": when})
        admission._set_transfer_batch(target)
        new = periods.create({"admission_id": admission.id, "student_id": admission.student_id.id,
                              "batch_id": target.id, "start": when})
        self.env["coaching.transfer"].sudo().with_context({}).create({
            "admission_id": admission.id, "previous_id": old.id, "current_id": new.id,
            "actor_id": self.env.uid, "effective_at": when, "reason": reason,
        })
        admission._event(self.env._("Transferred from %(old_batch)s to %(target)s",
                                    old_batch=source.name, target=target.name))


class Transfer(models.Model):
    _name = "coaching.transfer"
    _inherit = "coaching.report.export"
    _description = "Batch transfer history"
    _order = "effective_at desc, id desc"
    _rec_name = "admission_id"

    admission_id = fields.Many2one("coaching.admission", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="admission_id.company_id", store=True, index=True)
    student_id = fields.Many2one(related="admission_id.student_id")
    previous_id = fields.Many2one("gt.coaching.membership", required=True, ondelete="restrict")
    current_id = fields.Many2one("gt.coaching.membership", required=True, ondelete="restrict")
    source_batch_id = fields.Many2one(related="previous_id.batch_id", string="From batch", store=True)
    destination_id = fields.Many2one(related="current_id.batch_id", string="To batch", store=True)
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    effective_at = fields.Datetime(required=True)
    reason = fields.Text(required=True)
    _once = models.Constraint("UNIQUE(previous_id)", "This membership was already transferred.")
    _arrival = models.Constraint("UNIQUE(current_id)", "This destination membership already has a transfer.")


class TransferReport(models.AbstractModel):
    _name = "report.gt_coaching_centre.transfer_history"
    _description = "Batch transfer report"

    def _get_report_values(self, docids, data=None):
        docs = self.env["coaching.transfer"].browse(docids)
        docs.check_access("read")
        return {"docs": docs, "doc_model": docs._name, "doc_ids": docs.ids}
