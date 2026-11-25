from collections import defaultdict

from odoo import models


class TransferOrder(models.Model):
    _name = 'jin.transfer.order'
    _inherit = ['jin.transfer.order', 'jin.backdate.mixin']

    def _jin_backdate_now(self):
        """Saving Backdate To on a Transfer Order backdates its created date, date and number."""
        for order in self:
            value = order.sudo().jin_backdate
            if order.state == 'draft' and order.scheduled_date != value:
                order.write({'scheduled_date': value})
            order._jin_mark_backdated(value)
        self.env['jin.backdate.resequence']._jin_reshuffle(
            self, lambda o: o.scheduled_date, ('company_id',))

    def action_accept(self):
        # Check the source stock on the backdate (and every later day) before Accept.
        for order in self:
            value = order._jin_backdate_value()
            if not value:
                continue
            need = defaultdict(float)
            for line in order.line_ids:
                product = line.product_id
                if product.type == 'product':
                    need[(product, order.location_src_id)] += line.product_uom_id._compute_quantity(
                        line.product_uom_qty, product.uom_id)
            self.env['stock.move']._jin_check_stock_needs(need, value)
        return super().action_accept()

    def _jin_create_leg(self, leg, src, dest, items, user, reserve):
        # Every leg (out, in-transit, in) of a backdated order is a backdated transfer with
        # the order's date and reference, so its stock moves and valuation get that date.
        picking = super()._jin_create_leg(leg, src, dest, items, user, reserve)
        value = self._jin_backdate_value()
        if value and picking:
            self._jin_propagate_backdate(picking, value)
        return picking
