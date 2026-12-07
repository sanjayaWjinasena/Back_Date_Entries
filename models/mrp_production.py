from odoo import _, fields, models
from odoo.exceptions import UserError

from .backdate_mixin import CTX_KEY, CTX_REF, GROUP, ctx_backdate, to_ctx

# Backdate chosen in the Create Backorder popup, for the backorder MOs only (CTX_KEY
# keeps
# the MO's own backdate for what is produced now).
CTX_BACKORDER = "jin_backdate_backorder"
CTX_BACKORDER_REF = "jin_backdate_backorder_ref"

MRP_ORIGIN_TARGETS = (
    ("stock.picking", "origin"),
    ("mrp.production", "origin"),
    # transfers created later (e.g. at Confirm) take their Source from the group name
    ("procurement.group", "name"),
)


class MrpProduction(models.Model):
    _name = "mrp.production"
    _inherit = ["mrp.production", "jin.backdate.mixin"]

    def _jin_backdate_now(self):
        """Saving Backdate To on a manufacturing order backdates its created date,
        start and number."""
        for production in self:
            value = production.sudo().jin_backdate
            if (
                production.state not in ("done", "cancel")
                and production.date_start != value
            ):
                production.write({"date_start": value})
            production._jin_mark_backdated(value)
        self.env["jin.backdate.resequence"]._jin_reshuffle(
            self, lambda p: p.date_start, ("picking_type_id",), MRP_ORIGIN_TARGETS
        )

    def action_confirm(self):
        ctx = self.env.context
        # Confirm button (form) on a backdated MO: ask the date + reference of the
        # transfers
        # it creates (components brought from another warehouse...). Confirmations made
        # by
        # code never stop at a popup.
        if (
            ctx.get("jin_confirm_button")
            and not ctx.get("jin_backdate_prompted")
            and self.sudo().filtered("jin_backdate")
            and self.env.user.has_group(GROUP)
        ):
            return self.env["jin.backdate.prompt"].jin_open(
                self, "action_confirm", _("Backdate the transfers")
            )
        res = super().action_confirm()
        chosen = ctx_backdate(self.env)  # from the popup, if any
        for production in self.sudo().filtered("jin_backdate"):
            pickings = production.picking_ids.filtered(
                lambda p: p.state not in ("done", "cancel") and not p.jin_backdate
            )
            if pickings:
                pickings.write(
                    {
                        "jin_backdate": chosen or production.jin_backdate,
                        "jin_backdate_ref": self.env.context.get(CTX_REF)
                        or production.jin_backdate_ref,
                    }
                )
        return res

    def _split_productions(
        self, amounts=False, cancel_remaining_qty=False, set_consumed_qty=False
    ):
        # Backorder / split MOs of a backdated MO: the date entered in the Create
        # Backorder
        # popup, else the original MO's backdate (the backdate fields are not copied).
        productions = super()._split_productions(
            amounts=amounts,
            cancel_remaining_qty=cancel_remaining_qty,
            set_consumed_qty=set_consumed_qty,
        )
        chosen = self.env.context.get(CTX_BACKORDER)
        chosen_ref = self.env.context.get(CTX_BACKORDER_REF)
        for new in (productions - self).filtered(lambda p: not p.sudo().jin_backdate):
            source = (
                self.filtered(
                    lambda p, new=new: (
                        p.procurement_group_id == new.procurement_group_id
                    )
                )[:1]
                or self[:1]
            )
            source = source.sudo()
            value = (
                fields.Datetime.to_datetime(chosen) if chosen else source.jin_backdate
            )
            if value:
                new.sudo().write(
                    {
                        "jin_backdate": value,
                        "jin_backdate_ref": chosen_ref or source.jin_backdate_ref,
                    }
                )
        return productions

    def button_scrap(self):
        # Scrap from a backdated MO: the scrap dialog opens with its backdate filled in.
        res = super().button_scrap()
        value = self.sudo().jin_backdate
        if value and self.env.user.has_group(GROUP) and isinstance(res, dict):
            res["context"] = dict(
                res.get("context") or {},
                default_jin_backdate=to_ctx(value),
                default_jin_backdate_ref=self.sudo().jin_backdate_ref,
            )
        return res

    def button_mark_done(self):
        plain, groups = self._jin_group_by_backdate()
        if not groups:
            return super().button_mark_done()
        if plain or len(groups) > 1:
            raise UserError(
                _(
                    "Mark backdated manufacturing orders as done on their own, one "
                    "backdate at a time."
                )
            )
        value = next(iter(groups))
        res = super(
            MrpProduction, self.with_context(**{CTX_KEY: to_ctx(value)})
        ).button_mark_done()
        done = self.filtered(lambda p: p.state == "done")
        if done:
            for production in done:
                vals = {"date_finished": value}
                if not production.date_start or production.date_start > value:
                    vals["date_start"] = value
                production.with_context(force_date=True).write(vals)
            done._jin_mark_backdated(value)
            self.env["jin.backdate.resequence"]._jin_reshuffle(
                done, lambda p: p.date_start, ("picking_type_id",), MRP_ORIGIN_TARGETS
            )
        return res
