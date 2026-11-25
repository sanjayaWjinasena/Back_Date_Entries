from odoo import models

from .backdate_mixin import set_create_date


class AccountMove(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'jin.backdate.mixin']

    def _post(self, soft=True):
        backdates = {}
        for move in self:
            value = move._jin_backdate_value()
            if not value:
                continue
            backdates[move.id] = value
            day = move._jin_local_date(value)
            vals = {}
            if move.is_invoice(include_receipts=True) and move.invoice_date != day:
                vals['invoice_date'] = day
            if move.date != day:
                vals['date'] = day
            if vals:
                move.write(vals)

        posted = super()._post(soft=soft)

        backdated = posted.filtered(lambda m: m.id in backdates)
        for move in backdated:
            move._jin_mark_backdated(backdates[move.id])
            set_create_date(move.line_ids, backdates[move.id])
        if backdated:
            self.env['jin.backdate.resequence']._jin_resequence_moves(backdated)
        return posted
