"""Ask for the backdate when a backdated document creates its secondary documents.

Create Invoice (sales), Register Payment, Reverse (credit note) and Return already open
a
popup: a required Backdate section is added there (always shown to Back Date Entries
users), pre-filled from the source when it is backdated. Create
Bill
(purchases) opens no popup, so jin.backdate.prompt asks first. What the user enters goes
to
the new documents through the context (CTX_KEY / CTX_REF), instead of the source's
values.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .backdate_mixin import CTX_KEY, CTX_REF, to_ctx


class BackdateWizardMixin(models.AbstractModel):
    _name = "jin.backdate.wizard.mixin"
    _description = "Back Date Entries: backdate asked in a popup"

    # Backdating is mandatory while this module is installed (migration round): every
    # popup asks for it, pre-filled when the source document is backdated. Users outside
    # the Back Date Entries group do not see the section (view groups) and
    # _jin_backdate_context() then passes nothing. A plain default, not a compute: a
    # compute without dependencies is not run when the popup opens (it stayed False).
    jin_backdate_show = fields.Boolean(default=True)
    jin_backdate = fields.Datetime(
        string="Backdate To",
        compute="_compute_jin_backdate_defaults",
        store=True,
        readonly=False,
    )
    jin_backdate_ref = fields.Char(
        string="Backdate Reference",
        compute="_compute_jin_backdate_defaults",
        store=True,
        readonly=False,
    )
    jin_backdate_from = fields.Date(
        default=lambda self: self.env.company.jin_backdate_from
    )

    def _jin_backdate_sources(self):
        """The documents the popup creates from (overridden per wizard)."""
        return self.env["account.move"]

    def _jin_backdated_sources(self):
        sources = self._jin_backdate_sources().sudo()
        if "jin_backdate" not in sources._fields:
            return sources.browse()
        return sources.filtered("jin_backdate")

    # Field(s) of the popup that hold its source documents (set per popup). The
    # pre-fill depends on them: without dependencies it is computed only when a popup
    # is created on the server (jin.backdate.prompt), never when Odoo opens one in the
    # browser, so Register Payment showed empty fields for a backdated invoice.
    _jin_backdate_source_fields = ()

    @api.depends(lambda self: self._jin_backdate_source_fields)
    def _compute_jin_backdate_defaults(self):
        for wizard in self:
            backdated = wizard._jin_backdated_sources()
            latest = backdated.sorted("jin_backdate")[-1:] if backdated else backdated
            wizard.jin_backdate = latest.jin_backdate if latest else False
            wizard.jin_backdate_ref = latest.jin_backdate_ref if latest else False

    def _jin_backdate_context(self):
        """Context carrying the chosen backdate to the documents created next."""
        self.ensure_one()
        if not (self.jin_backdate_show and self.jin_backdate):
            return {}
        if not (self.jin_backdate_ref or "").strip():
            raise UserError(
                _(
                    "Enter the Backdate Reference (old ERP number) for the new "
                    "documents."
                )
            )
        return {CTX_KEY: to_ctx(self.jin_backdate), CTX_REF: self.jin_backdate_ref}


class SaleAdvancePaymentInv(models.TransientModel):
    _name = "sale.advance.payment.inv"
    _inherit = ["sale.advance.payment.inv", "jin.backdate.wizard.mixin"]
    _jin_backdate_source_fields = ("sale_order_ids",)

    def _jin_backdate_sources(self):
        return self.sale_order_ids

    def create_invoices(self):
        return super(
            SaleAdvancePaymentInv, self.with_context(**self._jin_backdate_context())
        ).create_invoices()


class AccountPaymentRegister(models.TransientModel):
    _name = "account.payment.register"
    _inherit = ["account.payment.register", "jin.backdate.wizard.mixin"]
    _jin_backdate_source_fields = ("line_ids",)

    def _jin_backdate_sources(self):
        return self.line_ids.move_id

    def _create_payments(self):
        # Paying backdated invoices / bills: the payment takes the backdate and
        # reference
        # entered in the popup (pre-filled with the latest invoice's).
        return super(
            AccountPaymentRegister, self.with_context(**self._jin_backdate_context())
        )._create_payments()


class AccountMoveReversal(models.TransientModel):
    _name = "account.move.reversal"
    _inherit = ["account.move.reversal", "jin.backdate.wizard.mixin"]
    _jin_backdate_source_fields = ("move_ids",)

    def _jin_backdate_sources(self):
        return self.move_ids

    def reverse_moves(self, is_modify=False):
        return super(
            AccountMoveReversal, self.with_context(**self._jin_backdate_context())
        ).reverse_moves(is_modify=is_modify)


class StockReturnPicking(models.TransientModel):
    _name = "stock.return.picking"
    _inherit = ["stock.return.picking", "jin.backdate.wizard.mixin"]
    _jin_backdate_source_fields = ("picking_id",)

    def _jin_backdate_sources(self):
        return self.picking_id

    def create_returns(self):
        return super(
            StockReturnPicking, self.with_context(**self._jin_backdate_context())
        ).create_returns()


class MrpProductionBackorder(models.TransientModel):
    _name = "mrp.production.backorder"
    _inherit = ["mrp.production.backorder", "jin.backdate.wizard.mixin"]
    _jin_backdate_source_fields = ("mrp_production_ids",)

    def _jin_backdate_sources(self):
        return self.mrp_production_ids

    def action_backorder(self):
        # The entered date goes to the backorder MOs only; what is produced now keeps
        # the
        # MO's own backdate.
        ctx = self._jin_backdate_context()
        wizard = self
        if ctx:
            wizard = self.with_context(
                jin_backdate_backorder=ctx[CTX_KEY],
                jin_backdate_backorder_ref=ctx[CTX_REF],
            )
        return super(MrpProductionBackorder, wizard).action_backorder()


class BackdatePrompt(models.TransientModel):
    """Popup asked before a button that has none of its own (Create Bill)."""

    _name = "jin.backdate.prompt"
    _inherit = "jin.backdate.wizard.mixin"
    _description = "Back Date Entries: ask the backdate"
    _jin_backdate_source_fields = ("res_model", "res_ids")

    res_model = fields.Char(required=True)
    res_ids = fields.Char(required=True)
    method = fields.Char(required=True)
    # Studio-made buttons (Create RFQ on a Purchase Request, Create Transfer on a
    # Material
    # Request) are server actions, not methods: the prompt runs the action instead.
    server_action_id = fields.Many2one("ir.actions.server", ondelete="cascade")

    def _jin_backdate_sources(self):
        ids = [int(i) for i in (self.res_ids or "").split(",") if i]
        return (
            self.env[self.res_model].browse(ids)
            if self.res_model
            else self.env["account.move"]
        )

    def action_confirm(self):
        self.ensure_one()
        records = self._jin_backdate_sources().with_context(
            jin_backdate_prompted=True, **self._jin_backdate_context()
        )
        if self.server_action_id:
            return self.server_action_id.with_context(
                records.env.context,
                active_model=records._name,
                active_id=records[:1].id,
                active_ids=records.ids,
            ).run()
        return getattr(records, self.method)()

    @api.model
    def jin_open(self, records, method, title, server_action=None):
        prompt = self.create(
            {
                "res_model": records._name,
                "res_ids": ",".join(map(str, records.ids)),
                "method": method,
                "server_action_id": server_action.id if server_action else False,
            }
        )
        return {
            "type": "ir.actions.act_window",
            "name": title,
            "res_model": self._name,
            "res_id": prompt.id,
            "view_mode": "form",
            "target": "new",
        }
