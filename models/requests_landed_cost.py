"""Backdating for Purchase Requests, Material Requests, make-to-order and landed costs.

- Purchase Request (BugFix-Purchase purchase_request) -> the RFQ made by Create RFQ
  (purchase.order.created_from_pr_no, purchase.order.line.request_id).
- Material Request (BugFix-Stock material_request) -> the transfer made by Create
  Transfer
  (stock.picking.created_from_material_request_no).
- Make-to-order: manufacturing orders and RFQs created when a backdated sales order is
  confirmed follow the sales order.
- Landed costs: date, valuation layers and journal entry follow the backdate.
"""

from odoo import _, api, models
from odoo.exceptions import UserError

from .backdate_mixin import (
    CTX_KEY,
    CTX_REF,
    GROUP,
    ctx_backdate,
    set_create_date,
    to_ctx,
)


class _RequestBackdate(models.AbstractModel):
    """Requests are numbered when created (name), so backdating moves their created date
    and renumbers them into date order straight away."""

    _name = "jin.backdate.request.mixin"
    _inherit = "jin.backdate.mixin"
    _description = "Back Date Entries: requests"

    # Exact text copies of a request number that follow it when it is renumbered.
    _jin_request_origin_targets = ()

    def _jin_backdate_now(self):
        for request in self:
            request._jin_mark_backdated(request.sudo().jin_backdate)
        self.env["jin.backdate.resequence"]._jin_reshuffle(
            self,
            lambda r: r.create_date,
            (),
            self._jin_request_origin_targets,
            number_field="name",
        )


class PurchaseRequest(models.Model):
    _name = "purchase_request"
    _inherit = ["purchase_request", "jin.backdate.request.mixin"]
    _jin_request_origin_targets = (("purchase.order", "origin"),)


class MaterialRequest(models.Model):
    _name = "material_request"
    _inherit = ["material_request", "jin.backdate.request.mixin"]
    _jin_request_origin_targets = (("stock.picking", "origin"),)


class CashPurchase(models.Model):
    # PR / non-inventory PR -> Convert to Cash Purchase
    _name = "purchase_request_cas"
    _inherit = ["purchase_request_cas", "jin.backdate.request.mixin"]
    _jin_backdate_parents = ("created_from_pr_no", "created_from_npr_no")


class NonInventoryRequest(models.Model):
    _name = "pr_non_inventory"
    _inherit = ["pr_non_inventory", "jin.backdate.request.mixin"]


class NonInventoryPurchaseOrder(models.Model):
    # Non-inventory PR / Cash Purchase -> Create Non-Inventory PO
    _name = "po_non_inventory"
    _inherit = ["po_non_inventory", "jin.backdate.request.mixin"]
    _jin_backdate_parents = ("created_from_pr_no", "created_from_cp_no")


class AccountMoveCash(models.Model):
    _inherit = "account.move"

    # Cash Issue / Settle Cash (cash purchase) and Create Invoice Journal (non-inventory
    # PO)
    _jin_backdate_parents = ("reversed_entry_id", "cre", "created_from_npo_no")


class AccountPaymentCash(models.Model):
    _inherit = "account.payment"

    _jin_backdate_parents = (
        "cre",
        "many2one_field_4CPvU",
        "created_from_npo_no",
        "many2one_field_rpsBC",
    )


# Buttons on a backdated request that create the next document. They are server actions,
# so the popup is opened from ir.actions.server.run.
REQUEST_BUTTONS = {
    "BugFix-Purchase.action_copy_pr_to_rfq_temp": (
        "purchase_request",
        "Backdate the RFQ",
    ),
    "BugFix-Stock.action_create_material_transfer": (
        "material_request",
        "Backdate the transfer",
    ),
    "BugFix-Purchase.action_copy_pr_to_cp_temp": (
        "purchase_request",
        "Backdate the cash purchase",
    ),
    "BugFix-Purchase.action_copy_cp_to_po_temp": (
        "purchase_request_cas",
        "Backdate the RFQ",
    ),
    "BugFix-Purchase.action_copy_cp_to_npo_temp": (
        "purchase_request_cas",
        "Backdate the non-inventory PO",
    ),
    "BugFix-Purchase.action_cash_issued_cp_cash_purchase_cash_issued": (
        "purchase_request_cas",
        "Backdate the cash issue entry",
    ),
    "BugFix-Purchase.action_cash_settled_cp_cash_purchase_cash_settled": (
        "purchase_request_cas",
        "Backdate the cash settlement entry",
    ),
    "BugFix-Purchase.action_copy_npr_to_npo_temp": (
        "pr_non_inventory",
        "Backdate the non-inventory PO",
    ),
    "BugFix-Purchase.action_copy_npr_to_cp_temp": (
        "pr_non_inventory",
        "Backdate the cash purchase",
    ),
    "BugFix-Purchase.action_npo_invoice_journal": (
        "po_non_inventory",
        "Backdate the invoice journal",
    ),
}
REQUEST_MODELS = {model for model, _title in REQUEST_BUTTONS.values()}


class IrActionsServer(models.Model):
    _inherit = "ir.actions.server"

    def run(self):
        ctx = self.env.context
        if (
            len(self) == 1
            and not ctx.get("jin_backdate_prompted")
            and ctx.get("active_model") in REQUEST_MODELS
        ):
            for xmlid, (model, title) in REQUEST_BUTTONS.items():
                if ctx["active_model"] != model or self != self.env.ref(
                    xmlid, raise_if_not_found=False
                ):
                    continue
                ids = ctx.get("active_ids") or [ctx.get("active_id")]
                requests = self.env[model].browse([i for i in ids if i])
                if requests.sudo().filtered("jin_backdate") and self.env.user.has_group(
                    GROUP
                ):
                    return self.env["jin.backdate.prompt"].jin_open(
                        requests, "run", _(title), server_action=self
                    )
        return super().run()


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    # RFQ made from a backdated purchase request, or bought for a backdated sales order
    # (make-to-order / dropship: the PO line feeds the sales order's moves).
    _jin_backdate_parents = (
        "created_from_pr_no",
        "created_from_cp_no",
        "order_line.request_id",
        "order_line.cash_purchase_request",
        "order_line.move_dest_ids.group_id.sale_id",
        "order_line.sale_line_id.order_id",
        # components bought for a backdated manufacturing order
        "order_line.move_dest_ids.raw_material_production_id",
    )


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        # Procurement creates the RFQ first and its lines afterwards, so the link to the
        # backdated sales order / purchase request only exists once the lines are there.
        lines.order_id._jin_inherit_parent_backdate()
        return lines


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    # Manufacturing order created for a backdated sales order (make-to-order).
    _jin_backdate_parents = (
        "move_dest_ids.group_id.sale_id",
        "procurement_group_id.sale_id",
    )


class StockPicking(models.Model):
    _inherit = "stock.picking"

    # Full list: this file loads after helpdesk_ticket.py, which set the earlier ones.
    _jin_backdate_parents = (
        "backorder_id",
        "return_id",
        "helpdesk_ticket_id",
        "created_from_help_ticket",
        "created_from_material_request_no",
    )


class StockLandedCost(models.Model):
    _name = "stock.landed.cost"
    _inherit = ["stock.landed.cost", "jin.backdate.mixin"]

    # A landed cost made from a backdated vendor bill or for backdated receipts.
    _jin_backdate_parents = ("vendor_bill_id", "picking_ids")

    def _jin_backdate_now(self):
        for cost in self:
            value = cost.sudo().jin_backdate
            day = cost._jin_local_date(value)
            if cost.state == "draft" and cost.date != day:
                cost.write({"date": day})
            cost._jin_mark_backdated(value)
        self.env["jin.backdate.resequence"]._jin_reshuffle(
            self, lambda c: c.date, ("company_id",), ()
        )

    def button_validate(self):
        # Ask the date + reference of the valuation journal entry first.
        if (
            not self.env.context.get("jin_backdate_prompted")
            and self.sudo().filtered("jin_backdate")
            and self.env.user.has_group(GROUP)
        ):
            return self.env["jin.backdate.prompt"].jin_open(
                self, "button_validate", _("Backdate the landed cost entry")
            )
        plain, groups = self._jin_group_by_backdate()
        if not groups:
            return super().button_validate()
        if plain or len(groups) > 1:
            raise UserError(
                _(
                    "Validate backdated landed costs on their own, one backdate "
                    "at a time."
                )
            )
        value = next(iter(groups))
        day = self._jin_local_date(value)
        for cost in self.filtered(lambda c: c.date != day):
            cost.date = day  # the journal entry takes the landed cost's date
        # The popup's date goes to the journal entry and valuation layers; the landed
        # cost
        # keeps its own backdate.
        entry_value = ctx_backdate(self.env) or value
        ctx = {
            CTX_KEY: to_ctx(entry_value),
            CTX_REF: self.env.context.get(CTX_REF) or self[:1].sudo().jin_backdate_ref,
        }
        res = super(StockLandedCost, self.with_context(**ctx)).button_validate()
        done = self.filtered(lambda c: c.state == "done")
        if done:
            # Valuation layers are what the stock valuation report dates by.
            set_create_date(done.sudo().stock_valuation_layer_ids, entry_value)
            done._jin_mark_backdated(value)
        return res
