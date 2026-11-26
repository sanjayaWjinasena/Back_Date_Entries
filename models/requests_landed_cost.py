"""Backdating for Purchase Requests, Material Requests, make-to-order and landed costs.

- Purchase Request (BugFix-Purchase x_purchase_request) -> the RFQ made by Create RFQ
  (purchase.order.x_studio_created_from_pr_no, purchase.order.line.x_request_id).
- Material Request (BugFix-Stock x_material_request) -> the transfer made by Create Transfer
  (stock.picking.x_studio_created_from_material_request_no).
- Make-to-order: manufacturing orders and RFQs created when a backdated sales order is
  confirmed follow the sales order.
- Landed costs: date, valuation layers and journal entry follow the backdate.
"""
from odoo import _, api, models
from odoo.exceptions import UserError

from .backdate_mixin import CTX_KEY, CTX_REF, GROUP, set_create_date, to_ctx


class _RequestBackdate(models.AbstractModel):
    """Requests are numbered when created (x_name), so backdating moves their created date
    and renumbers them into date order straight away."""
    _name = 'jin.backdate.request.mixin'
    _inherit = 'jin.backdate.mixin'
    _description = 'Back Date Entries: requests'

    # Exact text copies of a request number that follow it when it is renumbered.
    _jin_request_origin_targets = ()

    def _jin_backdate_now(self):
        for request in self:
            request._jin_mark_backdated(request.sudo().jin_backdate)
        self.env['jin.backdate.resequence']._jin_reshuffle(
            self, lambda r: r.create_date, (), self._jin_request_origin_targets,
            number_field='x_name')


class PurchaseRequest(models.Model):
    _name = 'x_purchase_request'
    _inherit = ['x_purchase_request', 'jin.backdate.request.mixin']
    _jin_request_origin_targets = (('purchase.order', 'origin'),)


class MaterialRequest(models.Model):
    _name = 'x_material_request'
    _inherit = ['x_material_request', 'jin.backdate.request.mixin']
    _jin_request_origin_targets = (('stock.picking', 'origin'),)


# Buttons on a backdated request that create the next document. They are server actions,
# so the popup is opened from ir.actions.server.run.
REQUEST_BUTTONS = {
    'BugFix-Purchase.server_action_876_copy_pr_to_rfq_temp': ('x_purchase_request', 'Backdate the RFQ'),
    'BugFix-Stock.server_action_2406_create_material_transfer': ('x_material_request', 'Backdate the transfer'),
}


class IrActionsServer(models.Model):
    _inherit = 'ir.actions.server'

    def run(self):
        ctx = self.env.context
        if len(self) == 1 and not ctx.get('jin_backdate_prompted')                 and ctx.get('active_model') in ('x_purchase_request', 'x_material_request'):
            for xmlid, (model, title) in REQUEST_BUTTONS.items():
                if ctx['active_model'] != model or self != self.env.ref(xmlid, raise_if_not_found=False):
                    continue
                ids = ctx.get('active_ids') or [ctx.get('active_id')]
                requests = self.env[model].browse([i for i in ids if i])
                if requests.sudo().filtered('jin_backdate') and self.env.user.has_group(GROUP):
                    return self.env['jin.backdate.prompt'].jin_open(
                        requests, 'run', _(title), server_action=self)
        return super().run()


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    # RFQ made from a backdated purchase request, or bought for a backdated sales order
    # (make-to-order / dropship: the PO line feeds the sales order's moves).
    _jin_backdate_parents = ('x_studio_created_from_pr_no', 'order_line.x_request_id',
                             'order_line.move_dest_ids.group_id.sale_id',
                             'order_line.sale_line_id.order_id')


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        # Procurement creates the RFQ first and its lines afterwards, so the link to the
        # backdated sales order / purchase request only exists once the lines are there.
        lines.order_id._jin_inherit_parent_backdate()
        return lines


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    # Manufacturing order created for a backdated sales order (make-to-order).
    _jin_backdate_parents = ('move_dest_ids.group_id.sale_id', 'procurement_group_id.sale_id')


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    # Full list: this file loads after helpdesk_ticket.py, which set the earlier ones.
    _jin_backdate_parents = ('backorder_id', 'return_id',
                             'x_studio_helpdesk_ticket_id', 'x_studio_created_from_help_ticket',
                             'x_studio_created_from_material_request_no')


class StockLandedCost(models.Model):
    _name = 'stock.landed.cost'
    _inherit = ['stock.landed.cost', 'jin.backdate.mixin']

    # A landed cost made from a backdated vendor bill or for backdated receipts.
    _jin_backdate_parents = ('vendor_bill_id', 'picking_ids')

    def _jin_backdate_now(self):
        for cost in self:
            value = cost.sudo().jin_backdate
            day = cost._jin_local_date(value)
            if cost.state == 'draft' and cost.date != day:
                cost.write({'date': day})
            cost._jin_mark_backdated(value)
        self.env['jin.backdate.resequence']._jin_reshuffle(
            self, lambda c: c.date, ('company_id',), ())

    def button_validate(self):
        plain, groups = self._jin_group_by_backdate()
        if not groups:
            return super().button_validate()
        if plain or len(groups) > 1:
            raise UserError(_('Validate backdated landed costs on their own, one backdate at a time.'))
        value = next(iter(groups))
        day = self._jin_local_date(value)
        for cost in self.filtered(lambda c: c.date != day):
            cost.date = day     # the journal entry takes the landed cost's date
        ctx = {CTX_KEY: to_ctx(value), CTX_REF: self[:1].sudo().jin_backdate_ref}
        res = super(StockLandedCost, self.with_context(**ctx)).button_validate()
        done = self.filtered(lambda c: c.state == 'done')
        if done:
            # Valuation layers are what the stock valuation report dates by.
            set_create_date(done.sudo().stock_valuation_layer_ids, value)
            done._jin_mark_backdated(value)
        return res
