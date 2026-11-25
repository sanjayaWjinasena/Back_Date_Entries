from odoo import _, models
from odoo.exceptions import UserError

from .backdate_mixin import CTX_KEY, to_ctx


class RepairOrder(models.Model):
    _name = 'repair.order'
    _inherit = ['repair.order', 'jin.backdate.mixin']

    def action_repair_done(self):
        plain, groups = self._jin_group_by_backdate()
        if not groups:
            return super().action_repair_done()
        if plain or len(groups) > 1:
            raise UserError(_('End backdated repairs on their own, one backdate at a time.'))
        value = next(iter(groups))
        res = super(RepairOrder, self.with_context(**{CTX_KEY: to_ctx(value)})).action_repair_done()
        done = self.filtered(lambda r: r.state == 'done')
        if done:
            done._jin_mark_backdated(value)
            self.env['jin.backdate.resequence']._jin_reshuffle(
                done, lambda r: r.create_date, ('company_id',))
        return res
