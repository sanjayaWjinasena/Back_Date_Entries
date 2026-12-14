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


class ConsignmentHeader(models.Model):
    # Imports > Purchase Invoices (consignment). Backdating marks it and moves its
    # created date; its number is kept, as other import documents quote it as text.
    # The Vendor Dispatch entry (created_from_consignment) and the Custom Clearance
    # entry (created_from_consignment_1) follow it (popups below).
    _name = "consignment_header"
    _inherit = ["consignment_header", "jin.backdate.mixin"]

    def _jin_backdate_now(self):
        for consignment in self:
            consignment._jin_mark_backdated(consignment.sudo().jin_backdate)

    def _jin_custom_rate(self, day):
        """The Custom Exchange Rate of the consignment's currency valid on day, found
        the way the Vendor Dispatch action finds today's rate."""
        self.ensure_one()
        if "custom_currency_rate" not in self.env:
            return False
        sudo = self.sudo()
        currencies = self.env["custom_currency"].sudo()
        rates = self.env["custom_currency_rate"].sudo()
        custom_currency = currencies.search(
            [
                ("accounting_currency_id", "=", sudo.accounting_currency_id.id),
                ("accounting_active", "=", True),
            ],
            limit=1,
        )
        rate = rates.search(
            [
                ("custom_currency_id", "=", custom_currency.id),
                ("start_date", "<=", day),
                ("end_date", ">=", day),
            ],
            order="start_date desc",
            limit=1,
        )
        if not custom_currency:
            raise UserError(
                _(
                    "Consignment %(consignment)s cannot be backdated: there is no "
                    "active Custom Currency for %(currency)s. Create or activate it in "
                    "Purchase > Configuration > Imports Configurations > Custom "
                    "Currency Rates, then try again.",
                    currency=sudo.accounting_currency_id.name,
                    consignment=sudo.name,
                )
            )
        if not rate:
            raise UserError(
                _(
                    "Consignment %(consignment)s cannot be backdated to %(day)s: no "
                    "Custom Exchange Rate of %(currency)s covers that day. Add a rate "
                    "whose Start Date and End Date include %(day)s in Purchase > "
                    "Configuration > Imports Configurations > Custom Currency Rates, "
                    "then try again.",
                    currency=sudo.accounting_currency_id.name,
                    day=day.strftime("%d/%m/%Y"),
                    consignment=sudo.name,
                )
            )
        return rate.rate

    def _jin_dispatch_backdate(self):
        """The backdate of a Vendor Dispatch / Custom Clearance: the popup's date, else
        the consignment's."""
        self.ensure_one()
        return ctx_backdate(self.env) or self.sudo().jin_backdate

    # Rates stored by the Vendor Dispatch and Custom Duty (Custom Clearance) actions.
    _jin_backdated_rate_fields = (
        "vendor_dispatch_exchange_rate",
        "custom_clearance_exchange_rate",
    )

    def write(self, vals):
        # Vendor Dispatch and Custom Clearance store the rate they used (the one of the
        # document date); a backdated entry uses the rate of its backdate, as its
        # journal entry does.
        rate_fields = [f for f in self._jin_backdated_rate_fields if vals.get(f)]
        if rate_fields and len(self) == 1:
            value = self._jin_dispatch_backdate()
            if value:
                rate = self._jin_custom_rate(self._jin_local_date(value))
                if rate:
                    vals = dict(vals, **dict.fromkeys(rate_fields, rate))
        return super().write(vals)


class AccountMoveCash(models.Model):
    _inherit = "account.move"

    # Cash Issue / Settle Cash (cash purchase), Create Invoice Journal (non-inventory
    # PO), Vendor Dispatch and Custom Clearance (consignment)
    _jin_backdate_parents = (
        "reversed_entry_id",
        "cre",
        "created_from_npo_no",
        "created_from_consignment",
        "created_from_consignment_1",
    )

    def _jin_date_backdates(self):
        backdates = super()._jin_date_backdates()
        if "created_from_consignment" not in self._fields:
            return backdates
        # Vendor Dispatch values its entry at today's rate; a backdated one is valued
        # at the rate of its backdate: Total Amount x that rate on both lines.
        for move in self.filtered(
            lambda m: (
                m.id in backdates
                and m.state == "draft"
                and m.sudo().created_from_consignment
                and m.journal_id == m.company_id.vendor_despatch_journal_id
            )
        ):
            consignment = move.sudo().created_from_consignment
            day = move._jin_local_date(backdates[move.id])
            rate = consignment._jin_custom_rate(day)
            if not rate:
                continue
            amount = consignment.total_amount * rate
            updates = []
            for line in move.line_ids.filtered(lambda ln: ln.debit or ln.credit):
                side = "debit" if line.debit else "credit"
                updates.append((1, line.id, {side: amount}))
            move.write({"line_ids": updates})
        return backdates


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
    "BugFix-Stock.action_imp_consignment_vendor_despatch": (
        "consignment_header",
        "Backdate the vendor dispatch entry",
    ),
    "BugFix-Stock.action_imp_consignment_custom_duty": (
        "consignment_header",
        "Backdate the custom clearance entry",
    ),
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
