from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

from .backdate_mixin import CTX_KEY, CTX_REF, ctx_backdate, set_create_date, to_ctx


class StockMove(models.Model):
    _inherit = "stock.move"

    jin_backdated = fields.Boolean(
        string="Backdated", copy=False, readonly=True, index=True
    )
    jin_backdate_ref = fields.Char(
        string="Backdate Reference", copy=False, readonly=True
    )

    def _jin_source_document(self):
        """The backdated document this move belongs to (transfer, scrap, MO, repair)."""
        self.ensure_one()
        for fname in (
            "picking_id",
            "scrap_id",
            "raw_material_production_id",
            "production_id",
            "repair_id",
        ):
            if fname in self._fields and self[fname]:
                return self[fname]
        return False

    def _action_done(self, cancel_backorder=False):
        value = ctx_backdate(self.env)
        if not value:
            return super()._action_done(cancel_backorder=cancel_backorder)
        self._jin_check_backdated_stock(value)
        # Reference first: the valuation journal entries posted inside super() read it.
        ctx_ref = self.env.context.get(CTX_REF)
        for move in self.filtered(lambda m: not m.jin_backdate_ref):
            source = move._jin_source_document()
            ref = (
                source
                and "jin_backdate_ref" in source._fields
                and source.sudo().jin_backdate_ref
            ) or ctx_ref
            if ref:
                move.jin_backdate_ref = ref
        day = fields.Date.context_today(self, timestamp=value)
        # force_period_date dates the valuation journal entries (stock_account).
        moves = super(StockMove, self.with_context(force_period_date=day))._action_done(
            cancel_backorder=cancel_backorder
        )
        done = moves.filtered(lambda m: m.state == "done")
        if done:
            done.write({"date": value, "jin_backdated": True})
            ctx_ref = self.env.context.get(CTX_REF)
            for move in done:
                source = move._jin_source_document()
                ref = (
                    source
                    and "jin_backdate_ref" in source._fields
                    and source.sudo().jin_backdate_ref
                ) or ctx_ref
                if ref:
                    move.jin_backdate_ref = ref
            done.move_line_ids.write({"date": value})
            set_create_date(done, value)
            set_create_date(done.move_line_ids, value)
            set_create_date(done.sudo().stock_valuation_layer_ids, value)
        return moves

    def _jin_check_backdated_stock(self, value):
        """Refuse a backdated move that takes stock which was not there on that date.

        Odoo only checks today's stock. For every storable product leaving an internal
        location, rebuild the location's stock from the done move lines: there must be
        enough on the backdate, and taking it must not make any later day negative.
        """
        need = defaultdict(float)
        for line in self.filtered(
            lambda m: m.state not in ("done", "cancel")
        ).move_line_ids:
            product, source, dest = (
                line.product_id,
                line.location_id,
                line.location_dest_id,
            )
            if product.type != "product" or source.usage != "internal":
                continue
            if (
                dest.parent_path
                and source.parent_path
                and dest.parent_path.startswith(source.parent_path)
            ):
                continue  # stays inside the same location
            qty = line.product_uom_id._compute_quantity(line.quantity, product.uom_id)
            if qty > 0:
                need[(product, source)] += qty
        self._jin_check_stock_needs(need, value)

    def _jin_planned_needs(self):
        """{(product, source location): qty} this move set will take, before anything is
        reserved: the entered quantity, else the demand."""
        need = defaultdict(float)
        for move in self.filtered(lambda m: m.state not in ("done", "cancel")):
            product, source, dest = (
                move.product_id,
                move.location_id,
                move.location_dest_id,
            )
            if product.type != "product" or source.usage != "internal":
                continue
            if (
                dest.parent_path
                and source.parent_path
                and dest.parent_path.startswith(source.parent_path)
            ):
                continue
            qty = move.quantity if move.quantity > 0 else move.product_uom_qty
            qty = move.product_uom._compute_quantity(qty, product.uom_id)
            if qty > 0:
                need[(product, source)] += qty
        return need

    def _jin_check_stock_needs(self, need, value):
        """Raise if taking `need` on `value` was not possible, or would make a later
        day negative."""
        if not need:
            return

        def shown(when):
            return fields.Datetime.context_timestamp(self, when).strftime("%d/%m/%Y")

        Line = self.env["stock.move.line"].sudo()
        problems = []
        for (product, location), qty in need.items():
            tree = set(
                self.env["stock.location"]
                .sudo()
                .search([("id", "child_of", location.id)])
                .ids
            )
            history = Line.search_read(
                [
                    ("product_id", "=", product.id),
                    ("state", "=", "done"),
                    "|",
                    ("location_id", "in", list(tree)),
                    ("location_dest_id", "in", list(tree)),
                ],
                ["date", "quantity_product_uom", "location_id", "location_dest_id"],
                order="date, id",
            )
            balance, later = 0.0, []
            for row in history:
                comes_in = row["location_dest_id"][0] in tree
                goes_out = row["location_id"][0] in tree
                if comes_in == goes_out:
                    continue
                delta = (
                    row["quantity_product_uom"]
                    if comes_in
                    else -row["quantity_product_uom"]
                )
                if row["date"] <= value:
                    balance += delta
                else:
                    later.append((row["date"], delta))
            rounding = product.uom_id.rounding
            if float_compare(balance, qty, precision_rounding=rounding) < 0:
                problems.append(
                    _(
                        "%(product)s in %(location)s on %(date)s: %(available)s "
                        "available, "
                        "%(needed)s needed.",
                        product=product.display_name,
                        location=location.display_name,
                        date=shown(value),
                        available=round(balance, 4),
                        needed=round(qty, 4),
                    )
                )
                continue
            running = balance - qty
            for when, delta in later:
                running += delta
                if float_compare(running, 0.0, precision_rounding=rounding) < 0:
                    problems.append(
                        _(
                            "%(product)s in %(location)s: taking %(needed)s on "
                            "%(date)s would make "
                            "stock negative on %(negative_on)s (%(running)s).",
                            product=product.display_name,
                            location=location.display_name,
                            needed=round(qty, 4),
                            date=shown(value),
                            negative_on=shown(when),
                            running=round(running, 4),
                        )
                    )
                    break
        if problems:
            raise UserError(
                _("Not enough stock on the backdate:\n%s", "\n".join(problems))
            )


class StockPicking(models.Model):
    _name = "stock.picking"
    _inherit = ["stock.picking", "jin.backdate.mixin"]

    def _jin_backdate_now(self):
        """Saving Backdate To on a transfer backdates its created date, scheduled date
        and number."""
        for picking in self:
            value = picking.sudo().jin_backdate
            if (
                picking.state not in ("done", "cancel")
                and picking.scheduled_date != value
            ):
                picking.write({"scheduled_date": value})
            picking._jin_mark_backdated(value)
        self.env["jin.backdate.resequence"]._jin_reshuffle(
            self, lambda p: p.date_done or p.scheduled_date, ("picking_type_id",)
        )

    def button_validate(self):
        # For backdated transfers, check the stock on the backdate first, so this
        # message
        # comes before Odoo's "no quantities reserved" (nothing is reserved when today's
        # stock is gone). Uses the entered quantities, else the demand.
        for picking in self.filtered(lambda p: p.state not in ("done", "cancel")):
            value = picking._jin_backdate_value()
            if value:
                moves = picking.move_ids
                moves._jin_check_stock_needs(moves._jin_planned_needs(), value)
        return super().button_validate()

    def _action_done(self):
        plain, groups = self._jin_group_by_backdate()
        res = True
        if plain:
            res = super(StockPicking, plain)._action_done()
        backdated = self.browse()
        for value, pickings in groups.items():
            super(
                StockPicking, pickings.with_context(**{CTX_KEY: to_ctx(value)})
            )._action_done()
            done = pickings.filtered(lambda p: p.state == "done")
            if done:
                done.write({"date_done": value})
                done._jin_mark_backdated(value)
                backdated |= done
        if backdated:
            self.env["jin.backdate.resequence"]._jin_reshuffle(
                backdated,
                lambda p: p.date_done or p.scheduled_date,
                ("picking_type_id",),
            )
        return res


class StockQuant(models.Model):
    _name = "stock.quant"
    _inherit = ["stock.quant", "jin.backdate.mixin"]

    def _jin_backdate_limit_date(self):
        # A quant can be months old; the count being backdated is entered today.
        return fields.Date.context_today(self)

    @api.model
    def _get_inventory_fields_write(self):
        return super()._get_inventory_fields_write() + [
            "jin_backdate",
            "jin_backdate_ref",
        ]

    def _apply_inventory(self):
        plain, groups = self._jin_group_by_backdate()
        if plain:
            super(StockQuant, plain)._apply_inventory()
        for value, quants in groups.items():
            by_ref = defaultdict(self.browse)
            for quant in quants:
                by_ref[quant.sudo().jin_backdate_ref] |= quant
            for ref, same_ref in by_ref.items():
                # The reference ends up on the inventory moves (the count itself is
                # reset).
                super(
                    StockQuant,
                    same_ref.with_context(**{CTX_KEY: to_ctx(value), CTX_REF: ref}),
                )._apply_inventory()
            # Like accounting_date, the backdate is for this count only.
            quants.sudo().write({"jin_backdate": False, "jin_backdate_ref": False})


class StockScrap(models.Model):
    _name = "stock.scrap"
    _inherit = ["stock.scrap", "jin.backdate.mixin"]

    def do_scrap(self):
        plain, groups = self._jin_group_by_backdate()
        res = True
        if plain:
            res = super(StockScrap, plain).do_scrap()
        backdated = self.browse()
        for value, scraps in groups.items():
            super(
                StockScrap, scraps.with_context(**{CTX_KEY: to_ctx(value)})
            ).do_scrap()
            scraps.write({"date_done": value})
            scraps._jin_mark_backdated(value)
            backdated |= scraps
        if backdated:
            self.env["jin.backdate.resequence"]._jin_reshuffle(
                backdated, lambda s: s.date_done or s.create_date, ("company_id",)
            )
        return res
