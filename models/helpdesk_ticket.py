from odoo import models


class HelpdeskTicket(models.Model):
    _name = 'helpdesk.ticket'
    _inherit = ['helpdesk.ticket', 'jin.backdate.mixin']

    def _jin_backdate_now(self):
        """Saving Backdate To on a ticket backdates its created date and ticket number.

        The SLA deadline was computed when the ticket was created and is not recomputed.
        """
        for ticket in self:
            ticket._jin_mark_backdated(ticket.sudo().jin_backdate)
        self.env['jin.backdate.resequence']._jin_reshuffle(
            self, lambda t: t.create_date, (), number_field='ticket_ref')
