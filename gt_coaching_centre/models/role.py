from odoo import Command, fields, models
from odoo.exceptions import AccessError, ValidationError


ROLE_KEYS = [
    ("manager", "Centre Manager"),
    ("counselor", "Counsellor"),
    ("receptionist", "Receptionist"),
    ("faculty", "Faculty"),
    ("finance", "Accountant"),
    ("exam", "Exam Coordinator"),
]


class RoleAssignment(models.TransientModel):
    _name = "gt.coaching.role.assignment"
    _inherit = "coaching.report.export"
    _description = "Assign a coaching role"

    user_id = fields.Many2one("res.users", required=True, domain=[("share", "=", False)])
    role = fields.Selection(ROLE_KEYS, required=True)
    operation = fields.Selection([("grant", "Grant"), ("revoke", "Revoke")], default="grant", required=True)

    def action_apply(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("gt_coaching_centre.admin"):
            raise AccessError(self.env._("Only a Coaching Administrator can assign roles."))
        # Group membership applies to every company of the target user.
        user = self.user_id.sudo()
        if (not user.active or user.share or user.id == self.env.uid
                or user.company_ids - self.env.companies or user.has_group("base.group_system")
                or user.has_group("gt_coaching_centre.admin")):
            raise ValidationError(self.env._(
                "Select another active internal staff member, without administrator privileges, "
                "whose companies are all enabled in your session."
            ))
        if self.role not in dict(ROLE_KEYS):
            raise ValidationError(self.env._("Select a coaching role."))
        group = self.env.ref("gt_coaching_centre." + self.role)
        command = Command.link if self.operation == "grant" else Command.unlink
        user.write({"group_ids": [command(group.id)]})
        return {"type": "ir.actions.act_window_close"}
