from odoo import models

from .backdate_mixin import CTX_KEY, CTX_REF, set_create_date, to_ctx


class AccountMove(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'jin.backdate.mixin']

    # A credit note / reversal of a backdated entry inherits its backdate and reference.
    _jin_backdate_parents = ('reversed_entry_id',)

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
            move._jin_fill_inherited_backdate(backdates[move.id])
        if backdated:
            self.env['jin.backdate.resequence']._jin_resequence_moves(backdated)
        return posted

    def _jin_fill_inherited_backdate(self, value):
        """Entries backdated through their source (stock valuation entries of a backdated
        transfer, payments of a backdated invoice) also show Backdate To and the reference."""
        self.ensure_one()
        if self.sudo().jin_backdate:
            return
        stock_move = self['stock_move_id'] if 'stock_move_id' in self._fields else False
        ref = (self.env.context.get(CTX_REF)
               or (stock_move and stock_move.jin_backdate_ref)
               or (stock_move and stock_move.reference)
               or self.ref or self.name)
        self.sudo().write({'jin_backdate': value, 'jin_backdate_ref': ref})


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    def _create_payments(self):
        # Paying backdated invoices / bills: the payment takes their backdate and reference
        # (the latest one when several are paid together; a payment cannot predate them).
        invoices = self.line_ids.move_id.sudo().filtered('jin_backdate')
        if not invoices:
            return super()._create_payments()
        latest = invoices.sorted('jin_backdate')[-1]
        return super(AccountPaymentRegister, self.with_context(**{
            CTX_KEY: to_ctx(latest.jin_backdate), CTX_REF: latest.jin_backdate_ref,
        }))._create_payments()
