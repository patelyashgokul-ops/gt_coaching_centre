from odoo import models


class ReportExport(models.AbstractModel):
    _name = "coaching.report.export"
    _description = "Access checks for coaching exports"

    def _export_rows(self, fields, *, _is_toplevel_call=True):
        # Also protect ID-only exports, which need not fetch a normal field.
        self.check_access("read")
        for path in fields:
            if path and path[0] not in ("id", ".id"):
                name = path[0].split("@")[0].split(".")[0]
                self.check_field_access(self._fields[name], "read")
        return super()._export_rows(fields, _is_toplevel_call=_is_toplevel_call)
