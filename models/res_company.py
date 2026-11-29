from datetime import date

from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    jin_backdate_from = fields.Date(
        string="Backdating Allowed From",
        default=date(2026, 8, 1),
        help=(
            "Earliest date (Sri Lanka time) that Backdate To accepts for this company."
        ),
    )
