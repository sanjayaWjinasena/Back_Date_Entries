from odoo import _, models

from .backdate_mixin import CTX_REF, GROUP, ctx_backdate, set_create_date

PURCHASE_ORIGIN_TARGETS = (
    ("stock.picking", "origin"),
    ("account.move", "invoice_origin"),
    ("procurement.group", "name"),
)


class PurchaseOrder(models.Model):
    _name = "purchase.order"
    _inherit = ["purchase.order", "jin.backdate.mixin"]

    def button_confirm(self):
        ctx = self.env.context
        # Confirm Order on a backdated PO: ask the date + reference of the receipts
        # first.
        # Only from the form buttons (they send validate_analytic): confirmations made
        # by
        # code must never stop at a popup.
        if (
            ctx.get("validate_analytic")
            and not ctx.get("jin_backdate_prompted")
            and self.sudo().filtered("jin_backdate")
            and self.env.user.has_group(GROUP)
        ):
            return self.env["jin.backdate.prompt"].jin_open(
                self, "button_confirm", _("Backdate the receipts")
            )
        orders = self
        if ctx.get("jin_backdate_prompted"):
            orders = self.with_context(validate_analytic=True)
        return super(PurchaseOrder, orders).button_confirm()

    def button_approve(self, force=False):
        res = super().button_approve(force=force)
        chosen = ctx_backdate(self.env)  # from the Confirm popup, if any
        backdated = self.browse()
        for order in self.filtered(lambda o: o.state in ("purchase", "done")):
            value = order._jin_backdate_value()
            if not value:
                continue
            order.write({"date_approve": value, "date_order": value})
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
                        "jin_backdate_ref": self.env.context.get(CTX_REF)
                        or order.sudo().jin_backdate_ref,
                    }
                )
            backdated |= order
        if backdated:
            self.env["jin.backdate.resequence"]._jin_reshuffle(
                backdated,
                lambda o: o.date_approve or o.date_order,
                ("company_id",),
                PURCHASE_ORIGIN_TARGETS,
            )
        return res

    def _jin_backdate_now(self):
        """Saving Backdate To on an RFQ backdates it straight away."""
        for order in self:
            value = order.sudo().jin_backdate
            if (
                order.state in ("draft", "sent", "to approve")
                and order.date_order != value
            ):
                order.write({"date_order": value})
            order._jin_mark_backdated(value)
            set_create_date(order.order_line, value)
        self.env["jin.backdate.resequence"]._jin_reshuffle(
            self,
            lambda o: o.date_approve or o.date_order,
            ("company_id",),
            PURCHASE_ORIGIN_TARGETS,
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

    def action_create_invoice(self):
        # Create Bill on a backdated order: ask the bill's backdate and reference first.
        if (
            not self.env.context.get("jin_backdate_prompted")
            and self.sudo().filtered("jin_backdate")
            and self.env.user.has_group(GROUP)
        ):
            return self.env["jin.backdate.prompt"].jin_open(
                self, "action_create_invoice", _("Backdate the bill")
            )
        return super().action_create_invoice()
