from odoo import models

# Ticket fields holding documents created from the ticket (standard Helpdesk + Studio).
TICKET_DOCUMENT_FIELDS = (
    "sale_order",  # Sales Order (Fix-repair: computed from the field-service tasks)
    "sale_order_id",  # Ref. Sales Order
    "repair_ids",  # Repairs
    "picking_ids",  # Return Orders
    "repair_picking_ids",  # Movements
    "picking_id",  # Picking Id (Studio)
    "invoice_ids",  # Credit Notes
)
FINISHED_STATES = ("done", "cancel", "posted")


class HelpdeskTicket(models.Model):
    _name = "helpdesk.ticket"
    _inherit = ["helpdesk.ticket", "jin.backdate.mixin"]

    def _jin_backdate_now(self):
        """Saving Backdate To on a ticket backdates its created date and ticket number.

        The SLA deadline was computed when the ticket was created and is not recomputed.
        Documents already created from the ticket and not finished inherit the backdate.
        """
        for ticket in self:
            ticket._jin_mark_backdated(ticket.sudo().jin_backdate)
        self.env["jin.backdate.resequence"]._jin_reshuffle(
            self, lambda t: t.create_date, (), number_field="ticket_ref"
        )
        self._jin_backdate_ticket_documents()

    def write(self, vals):
        res = super().write(vals)
        # A document linked to the ticket after it was created (sales order, return,
        # credit note...) inherits the ticket's backdate and reference.
        if any(fname in vals for fname in TICKET_DOCUMENT_FIELDS):
            self.filtered(
                lambda t: t.sudo().jin_backdate
            )._jin_backdate_ticket_documents()
        return res

    def _jin_backdate_ticket_documents(self):
        for ticket in self:
            value = ticket.sudo().jin_backdate
            if not value:
                continue
            for fname in TICKET_DOCUMENT_FIELDS:
                if fname not in ticket._fields:
                    continue
                documents = ticket.sudo()[fname]
                if not documents or "jin_backdate" not in documents._fields:
                    continue
                if "state" in documents._fields:
                    documents = documents.filtered(
                        lambda d: d.state not in FINISHED_STATES
                    )
                ticket._jin_propagate_backdate(documents, value)


class RepairOrder(models.Model):
    _inherit = "repair.order"

    _jin_backdate_parents = ("ticket_id",)


class StockPicking(models.Model):
    _inherit = "stock.picking"

    # Fix-repair: repair movements are created with helpdesk_ticket_id; returns /
    # dispatches get it written after the return wizard creates them.
    # Backorders and returns of a backdated transfer inherit it too (all transfer
    # parents
    # are listed here because this module loads after stock.py).
    _jin_backdate_parents = (
        "backorder_id",
        "return_id",
        "helpdesk_ticket_id",
        "created_from_help_ticket",
    )


class SaleOrder(models.Model):
    _inherit = "sale.order"

    # Fix-repair: the ticket's sales order is made from its field-service task.
    _jin_backdate_parents = ("task_id.helpdesk_ticket_id",)


class ProjectTask(models.Model):
    _inherit = "project.task"

    def write(self, vals):
        res = super().write(vals)
        # On Upgrade testing the link is task.sale_order_id (the order's task_id stays
        # empty), so hand the ticket's backdate to the order when the task gets it.
        if (
            vals.get("sale_order_id")
            and "helpdesk_ticket_id" in self._fields
            and "sale_order_id" in self._fields
        ):
            for task in self.sudo():
                ticket = task.helpdesk_ticket_id
                order = task.sale_order_id
                if (
                    ticket
                    and order
                    and ticket.jin_backdate
                    and order.state not in FINISHED_STATES
                ):
                    ticket._jin_propagate_backdate(order, ticket.jin_backdate)
        return res
