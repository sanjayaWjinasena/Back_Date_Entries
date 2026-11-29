from odoo import _, models

from .backdate_mixin import CTX_REF, GROUP, ctx_backdate, set_create_date

SALE_ORIGIN_TARGETS = (
    ("stock.picking", "origin"),
    ("account.move", "invoice_origin"),
    ("purchase.order", "origin"),
    ("mrp.production", "origin"),
    ("procurement.group", "name"),
)


class SaleOrder(models.Model):
    _name = "sale.order"
    _inherit = ["sale.order", "jin.backdate.mixin"]

    def action_confirm(self):
        ctx = self.env.context
        # Confirm button on a backdated order: ask the date + reference of the
        # deliveries,
        # make-to-order MOs and RFQs first. Only from the form buttons (they send
        # validate_analytic): confirmations made by code must never stop at a popup.
        if (
            ctx.get("validate_analytic")
            and not ctx.get("jin_backdate_prompted")
            and self.sudo().filtered("jin_backdate")
            and self.env.user.has_group(GROUP)
        ):
            return self.env["jin.backdate.prompt"].jin_open(
                self,
                "action_confirm",
                _("Backdate the deliveries / manufacturing / purchases"),
            )
        orders = self
        if ctx.get("jin_backdate_prompted"):
            orders = self.with_context(validate_analytic=True)
        res = super(SaleOrder, orders).action_confirm()
        chosen = ctx_backdate(orders.env)  # from the popup, if any
        backdated = orders.browse()
        for order in orders.filtered(lambda o: o.state == "sale"):
            value = order._jin_backdate_value()
            if not value:
                continue
            order.write({"date_order": value})
            order._jin_mark_backdated(value)
            set_create_date(order.order_line, value)
            open_pickings = order.picking_ids.filtered(
                lambda p: (
                    p.state not in ("done", "cancel") and not p.sudo().jin_backdate
                )
            )
            if open_pickings:
                open_pickings.sudo().write(
                    {
                        "jin_backdate": chosen or value,
                        "jin_backdate_ref": orders.env.context.get(CTX_REF)
                        or order.sudo().jin_backdate_ref,
                    }
                )
            backdated |= order
        if backdated:
            orders.env["jin.backdate.resequence"]._jin_reshuffle(
                backdated, lambda o: o.date_order, ("company_id",), SALE_ORIGIN_TARGETS
            )
        return res

    def _jin_backdate_now(self):
        """Saving Backdate To on a quotation backdates it straight away."""
        for order in self:
            value = order.sudo().jin_backdate
            if order.state in ("draft", "sent") and order.date_order != value:
                order.write({"date_order": value})
            order._jin_mark_backdated(value)
            set_create_date(order.order_line, value)
        self.env["jin.backdate.resequence"]._jin_reshuffle(
            self, lambda o: o.date_order, ("company_id",), SALE_ORIGIN_TARGETS
        )

    def _prepare_invoice(self):
        vals = super()._prepare_invoice()
        value = (
            ctx_backdate(self.env) or self._jin_backdate_value()
        )  # popup value first
        if value and self.env.user.has_group(GROUP):
            vals["jin_backdate"] = value
            vals["jin_backdate_ref"] = (
                self.env.context.get(CTX_REF) or self.sudo().jin_backdate_ref
            )
        return vals
