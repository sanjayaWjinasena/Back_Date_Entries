from odoo import api, fields, models

from .backdate_mixin import CTX_KEY, ctx_backdate, set_create_date, to_ctx


class StockMove(models.Model):
    _inherit = 'stock.move'

    jin_backdated = fields.Boolean(string='Backdated', copy=False, readonly=True, index=True)

    def _action_done(self, cancel_backorder=False):
        value = ctx_backdate(self.env)
        if not value:
            return super()._action_done(cancel_backorder=cancel_backorder)
        day = fields.Date.context_today(self, timestamp=value)
        # force_period_date dates the valuation journal entries (stock_account).
        moves = super(StockMove, self.with_context(force_period_date=day))._action_done(
            cancel_backorder=cancel_backorder)
        done = moves.filtered(lambda m: m.state == 'done')
        if done:
            done.write({'date': value, 'jin_backdated': True})
            done.move_line_ids.write({'date': value})
            set_create_date(done, value)
            set_create_date(done.move_line_ids, value)
            set_create_date(done.sudo().stock_valuation_layer_ids, value)
        return moves


class StockPicking(models.Model):
    _name = 'stock.picking'
    _inherit = ['stock.picking', 'jin.backdate.mixin']

    def _action_done(self):
        plain, groups = self._jin_group_by_backdate()
        res = True
        if plain:
            res = super(StockPicking, plain)._action_done()
        backdated = self.browse()
        for value, pickings in groups.items():
            super(StockPicking, pickings.with_context(**{CTX_KEY: to_ctx(value)}))._action_done()
            done = pickings.filtered(lambda p: p.state == 'done')
            if done:
                done.write({'date_done': value})
                done._jin_mark_backdated(value)
                backdated |= done
        if backdated:
            self.env['jin.backdate.resequence']._jin_reshuffle(
                backdated, lambda p: p.date_done or p.scheduled_date, ('picking_type_id',))
        return res


class StockQuant(models.Model):
    _name = 'stock.quant'
    _inherit = ['stock.quant', 'jin.backdate.mixin']

    def _jin_backdate_limit_date(self):
        # A quant can be months old; the count being backdated is entered today.
        return fields.Date.context_today(self)

    @api.model
    def _get_inventory_fields_write(self):
        return super()._get_inventory_fields_write() + ['jin_backdate']

    def _apply_inventory(self):
        plain, groups = self._jin_group_by_backdate()
        if plain:
            super(StockQuant, plain)._apply_inventory()
        for value, quants in groups.items():
            super(StockQuant, quants.with_context(**{CTX_KEY: to_ctx(value)}))._apply_inventory()
            # Like accounting_date, the backdate is for this count only.
            quants.sudo().write({'jin_backdate': False})


class StockScrap(models.Model):
    _name = 'stock.scrap'
    _inherit = ['stock.scrap', 'jin.backdate.mixin']

    def do_scrap(self):
        plain, groups = self._jin_group_by_backdate()
        res = True
        if plain:
            res = super(StockScrap, plain).do_scrap()
        backdated = self.browse()
        for value, scraps in groups.items():
            super(StockScrap, scraps.with_context(**{CTX_KEY: to_ctx(value)})).do_scrap()
            scraps.write({'date_done': value})
            scraps._jin_mark_backdated(value)
            backdated |= scraps
        if backdated:
            self.env['jin.backdate.resequence']._jin_reshuffle(
                backdated, lambda s: s.date_done or s.create_date, ('company_id',))
        return res
