# Jinasena Back Date Entries

An Odoo 17 module for loading **opening balances with their real past dates**.

Odoo stamps the current date and time when you confirm an order, validate a transfer, finish a
manufacturing order or apply an inventory count. With this module, a user in the **Back Date
Entries** group sets **Backdate To** on the record before confirming it. The module then:

- puts that date on the business dates, the stock moves and move lines, the stock valuation
  layers, the valuation journal entries and the record's **created date**;
- marks the record **Backdated**: a ribbon on the form, a search filter and a chatter note with
  who backdated it and when it was really entered;
- **renumbers** the records that come after it in the same sequence, so numbers follow the dates.

## Covered documents

| Document | Backdated when you… | Dates set |
|---|---|---|
| Journal entries, invoices, bills, payments | Post | Accounting date, invoice date, created date |
| Sales orders | Confirm | Order date, created date; open deliveries and new invoices inherit the date |
| Purchase orders | Confirm | Order and confirmation date, created date; receipts and bills inherit it |
| Transfers (receipts, deliveries, internal) | Validate | Effective date, move and move line dates, valuation layer and its journal entry |
| Inventory adjustments (Physical Inventory) | Apply | The inventory moves and their valuation |
| Scrap | Validate | Date, moves and valuation |
| Manufacturing orders | Produce all / Mark as done | Start and end dates, component and finished moves, valuation |
| Repairs | End repair | Created date, moves and valuation |
| Helpdesk tickets | Save Backdate To | Created date; Ticket IDs Sequence renumbered by date (SLA deadline is not recomputed) |
| Documents from a backdated ticket (Fix-repair flow) | Created / linked | Repairs (ticket), repair movements and returns/dispatches (ticket stamped on the transfer), the sales order made from the ticket's field-service task, credit notes and return orders linked on the ticket inherit the ticket's backdate and reference; the sales order then hands them on to its deliveries and invoices. Field-service tasks themselves have no backdate. |
| Transfer Orders | Save Backdate To / Accept | Created date, scheduled date, number; Accept checks the source stock on the backdate; every leg transfer (out, in-transit, in) gets the order's backdate and reference |

## When the backdate is applied
- **Quotations / sales orders, RFQs / purchase orders, transfers, manufacturing orders,
  repairs:** as soon as Backdate To is saved. The created date and document date move to the
  backdate and the number is renumbered into date order (for example a quotation backdated to
  20/11 between S00037 (19/11) and S00038 (25/11) becomes S00038, and the later ones move up by
  one). Confirming or validating later keeps that date.
- **Journal entries, invoices, payments:** when posted (that is when they get their number).
- **Scrap and inventory counts:** when validated / applied.
- **Backdated From** (read-only, next to Backdate To) keeps the date the record was actually
  created.
- **Backdate Reference** (text) is required whenever Backdate To is set: the old ERP reference /
  sequence number. Deliveries, receipts and invoices created automatically from a backdated
  order inherit the order's backdate and reference, so they never ask for it. Inventory counts
  pass it on to their stock moves. Every search view can search by it.

## Completed transactions win
A backdated transaction is refused when it would take stock that an already completed
transaction (backdated or not) relied on. The completed transaction is never changed.

## Allowed dates
- **Latest:** the day before the record was really entered (yesterday for new records).
- **Earliest:** the company's **Backdating Allowed From** date (Settings › Companies, visible to
  Settings administrators), checked in Sri Lanka time. Default: 1 August 2026.
- The date picker greys out everything outside that range; the server refuses it too.

## Stock on the backdate
Odoo only checks today's stock. For backdated transfers, scrap, manufacturing components,
repairs and inventory reductions, the module rebuilds each source location's stock from the
done stock moves and refuses the operation if:

- there was not enough of the product in that location on the backdate, or
- taking it would make the stock negative on any later day.

The check is per product and location (lots and packages are not checked separately).
Receipts and other moves that only add stock are not checked. Load opening stock first, then
receipts, then deliveries, scrap and manufacturing, oldest first; costs follow posting order.

## Renumbering
After a backdated record is done, the module takes the records that share its number prefix
(for example `INV/2026/`, `S0`, `WH/IN/`) from the backdated date onwards and puts them back in
date order.

- **Journal entries** use Odoo's own Resequence tool. Journals locked with a hash, such as DESP
  on Clear-DB, and locked periods are skipped, and a chatter note says so.
- **Other documents** swap the numbers they already have, so no new numbers are used and no
  gaps appear. Exact copies of a changed number in Source Document fields (deliveries, invoices,
  purchase and manufacturing orders) follow it.
- Each renumbered record gets a "Renumbered from X to Y" note.

Renumbering changes numbers on documents that may already have been printed or emailed. Use
backdating for the opening-balance load only.

## Access
Give the **Back Date Entries** group (Settings › Users › Extra Rights) only to the people loading
opening balances. Nobody is in it after install.

## Branches
- Work on `upgrade-testing`, then open a PR into `main`.
- Bump the version for every change.
- This repo is local only for now. Nothing is pushed until the freeze on JinStage is lifted.
