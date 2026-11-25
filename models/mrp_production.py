from odoo import _, models
from odoo.exceptions import UserError

from .backdate_mixin import CTX_KEY, to_ctx

MRP_ORIGIN_TARGETS = (
    ('stock.picking', 'origin'),
    ('mrp.production', 'origin'),
)


class MrpProduction(models.Model):
    _name = 'mrp.production'
    _inherit = ['mrp.production', 'jin.backdate.mixin']

    def _jin_backdate_now(self):
        """Saving Backdate To on a manufacturing order backdates its created date, start and number."""
        for production in self:
            value = production.sudo().jin_backdate
            if production.state not in ('done', 'cancel') and production.date_start != value:
                production.write({'date_start': value})
            production._jin_mark_backdated(value)
        self.env['jin.backdate.resequence']._jin_reshuffle(
            self, lambda p: p.date_start, ('picking_type_id',), MRP_ORIGIN_TARGETS)

    def button_mark_done(self):
        plain, groups = self._jin_group_by_backdate()
        if not groups:
            return super().button_mark_done()
        if plain or len(groups) > 1:
            raise UserError(_('Mark backdated manufacturing orders as done on their own, one '
                              'backdate at a time.'))
        value = next(iter(groups))
        res = super(MrpProduction, self.with_context(**{CTX_KEY: to_ctx(value)})).button_mark_done()
        done = self.filtered(lambda p: p.state == 'done')
        if done:
            for production in done:
                vals = {'date_finished': value}
                if not production.date_start or production.date_start > value:
                    vals['date_start'] = value
                production.with_context(force_date=True).write(vals)
            done._jin_mark_backdated(value)
            self.env['jin.backdate.resequence']._jin_reshuffle(
                done, lambda p: p.date_start, ('picking_type_id',), MRP_ORIGIN_TARGETS)
        return res
