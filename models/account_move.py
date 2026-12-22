from odoo import api, fields, models

from .backdate_mixin import CTX_REF, set_create_date

BACKDATE_FIELDS = ("jin_backdate", "jin_backdate_ref")


class AccountPayment(models.Model):
    _inherit = "account.payment"

    def write(self, vals):
        # Backdate To and Backdate Reference live on the payment's journal entry
        # (_inherits). Odoo writes inherited fields to the entry one at a time, so the
        # entry's check saw Backdate To without its reference and refused a backdate
        # added to an already saved payment. Write both to the entry together.
        vals = dict(vals)
        backdate_vals = {k: vals.pop(k) for k in BACKDATE_FIELDS if k in vals}
        if backdate_vals:
            self.move_id.write(backdate_vals)
        return super().write(vals)


class AccountMove(models.Model):
    _name = "account.move"
    _inherit = ["account.move", "jin.backdate.mixin"]

    # A credit note / reversal of a backdated entry inherits its backdate and reference.
    _jin_backdate_parents = ("reversed_entry_id",)

    # Link to the document behind the entry: its Reference is only text and can be out
    # of
    # date after a renumbering; this always shows the document's current number.
    jin_source_document = fields.Reference(
        selection="_jin_source_document_models",
        string="Source Document",
        compute="_compute_jin_source_document",
    )

    @api.model
    def _jin_source_document_models(self):
        models_ = [
            ("mrp.production", "Manufacturing Order"),
            ("stock.picking", "Transfer"),
            ("stock.scrap", "Scrap"),
            ("repair.order", "Repair"),
            ("sale.order", "Sales Order"),
            ("purchase.order", "Purchase Order"),
        ]
        return [(m, label) for m, label in models_ if m in self.env]

    @api.depends("stock_move_id", "line_ids")
    def _compute_jin_source_document(self):
        allowed = dict(self._jin_source_document_models())
        for move in self:
            sudo = move.sudo()
            doc = (
                sudo.stock_move_id._jin_source_document()
                if sudo.stock_move_id
                else False
            )
            if not doc and "sale_line_ids" in sudo.line_ids._fields:
                doc = sudo.line_ids.sale_line_ids.order_id[:1]
            if not doc and "purchase_line_id" in sudo.line_ids._fields:
                doc = sudo.line_ids.purchase_line_id.order_id[:1]
            move.jin_source_document = (
                f"{doc._name},{doc.id}" if doc and doc._name in allowed else False
            )

    def _jin_date_backdates(self):
        """Give each backdated move its backdate as date (and invoice date) before it is
        posted. Returns {move id: backdate}."""
        backdates = {}
        for move in self:
            value = move._jin_backdate_value()
            if not value:
                continue
            backdates[move.id] = value
            day = move._jin_local_date(value)
            vals = {}
            if move.is_invoice(include_receipts=True) and move.invoice_date != day:
                vals["invoice_date"] = day
            if move.date != day:
                vals["date"] = day
            if vals:
                move.write(vals)
        return backdates

    def _jin_finish_backdates(self, backdates):
        """After posting: mark, move the created dates and renumber into date order."""
        backdated = self.filtered(lambda m: m.id in backdates)
        for move in backdated:
            move._jin_mark_backdated(backdates[move.id])
            set_create_date(move.line_ids, backdates[move.id])
            move._jin_fill_inherited_backdate(backdates[move.id])
        if backdated:
            self.env["jin.backdate.resequence"]._jin_resequence_moves(backdated)

    def _post(self, soft=True):
        backdates = self._jin_date_backdates()
        # The flag stops write() below from handling the state change a second time.
        posted = super(AccountMove, self.with_context(jin_backdate_posting=True))._post(
            soft=soft
        )
        posted = posted.with_env(self.env)
        posted._jin_finish_backdates(backdates)
        return posted

    def write(self, vals):
        # Entries posted by writing the state directly (server actions such as the
        # consignment's Vendor Dispatch) skip _post: backdate them here the same way.
        if vals.get("state") != "posted" or self.env.context.get(
            "jin_backdate_posting"
        ):
            return super().write(vals)
        drafts = self.filtered(lambda m: m.state == "draft")
        backdates = drafts._jin_date_backdates()
        res = super().write(vals)
        if backdates:
            drafts._jin_finish_backdates(backdates)
        return res

    def _jin_fill_inherited_backdate(self, value):
        """Entries backdated through their source (stock valuation entries of a
        backdated transfer, payments of a backdated invoice) also show Backdate To and
        the reference."""
        self.ensure_one()
        if self.sudo().jin_backdate:
            return
        stock_move = self["stock_move_id"] if "stock_move_id" in self._fields else False
        ref = (
            self.env.context.get(CTX_REF)
            or (stock_move and stock_move.jin_backdate_ref)
            or (stock_move and stock_move.reference)
            or self.ref
            or self.name
        )
        self.sudo().write({"jin_backdate": value, "jin_backdate_ref": ref})
