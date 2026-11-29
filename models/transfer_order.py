from odoo import _, models

from .backdate_mixin import CTX_REF, GROUP, ctx_backdate


class TransferOrder(models.Model):
    _name = "jin.transfer.order"
    _inherit = ["jin.transfer.order", "jin.backdate.mixin"]

    # A reverse request (items not received sent back) follows a backdated request.
    _jin_backdate_parents = ("jin_return_of_id",)

    def _jin_backdate_now(self):
        """Saving Backdate To on a Transfer Order backdates its created date, date and
        number."""
        for order in self:
            value = order.sudo().jin_backdate
            if order.state == "draft" and order.scheduled_date != value:
                order.write({"scheduled_date": value})
            order._jin_mark_backdated(value)
        self.env["jin.backdate.resequence"]._jin_reshuffle(
            self, lambda o: o.scheduled_date, ("company_id",)
        )

    def action_accept(self):
        # Accept on a backdated request: ask the date + reference of the dispatch leg
        # first.
        if (
            not self.env.context.get("jin_backdate_prompted")
            and self.sudo().filtered("jin_backdate")
            and self.env.user.has_group(GROUP)
        ):
            return self.env["jin.backdate.prompt"].jin_open(
                self, "action_accept", _("Backdate the dispatch")
            )
        # No stock check at Accept: Accept always works (Internal Transfer Request
        # 17.0.1.0.4). The backdated stock check runs when each transfer is validated.
        return super().action_accept()

    def _jin_create_leg(self, leg, src, dest, items, user, reserve):
        # Every leg (out, in-transit, in) of a backdated order is a backdated transfer
        # with
        # the order's date and reference, so its stock moves and valuation get that
        # date.
        # The date entered in the popup (Accept, or Validate of the previous leg) wins.
        picking = super()._jin_create_leg(leg, src, dest, items, user, reserve)
        value = ctx_backdate(self.env) or self._jin_backdate_value()
        if value and picking and not picking.sudo().jin_backdate:
            picking.sudo().write(
                {
                    "jin_backdate": value,
                    "jin_backdate_ref": self.env.context.get(CTX_REF)
                    or self.sudo().jin_backdate_ref,
                }
            )
        return picking


class StockPickingTransferLeg(models.Model):
    _inherit = "stock.picking"

    def button_validate(self):
        # Validating a backdated dispatch / in-transit leg creates the next leg: ask its
        # date
        # + reference first (the legs usually move on different days).
        ctx = self.env.context
        legs = self.filtered(
            lambda p: (
                p.jin_transfer_order_id
                and p.jin_to_leg in ("out", "transit")
                and p.state not in ("done", "cancel")
                and p.sudo().jin_backdate
            )
        )
        if (
            len(self) == 1
            and legs
            and not ctx.get("jin_backdate_prompted")
            and self.env.user.has_group(GROUP)
        ):
            title = (
                _("Backdate the in-transit leg")
                if self.jin_to_leg == "out"
                else _("Backdate the receipt leg")
            )
            return self.env["jin.backdate.prompt"].jin_open(
                self, "button_validate", title
            )
        return super().button_validate()
