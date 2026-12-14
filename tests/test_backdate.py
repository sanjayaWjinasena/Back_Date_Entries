from datetime import date, datetime

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestBackdate(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls, chart_template_ref=None):
        super().setUpClass(chart_template_ref=chart_template_ref)
        cls.group = cls.env.ref("Jinasena_Back_Date_Entries.group_back_date_entries")
        cls.env.user.groups_id |= cls.group
        cls.env.company.jin_backdate_from = date(2020, 1, 1)  # tests use 2026 dates
        cls.stock_location = (
            cls.env["stock.warehouse"]
            .search([("company_id", "=", cls.env.company.id)], limit=1)
            .lot_stock_id
        )
        cls.product_stock = cls.env["product.product"].create(
            {"name": "BD stored product", "type": "product", "standard_price": 10.0}
        )

    def _invoice(self, invoice_date, backdate=None):
        move = self.init_invoice(
            "out_invoice",
            partner=self.partner_a,
            invoice_date=invoice_date,
            amounts=[100.0],
        )
        if backdate:
            move.write({"jin_backdate": backdate, "jin_backdate_ref": "OLD-INV"})
        move.action_post()
        return move

    # 1. invoice lands between two invoices of the same period and takes the middle
    # number
    def test_invoice_renumbered_by_date(self):
        first = self._invoice(date(2026, 1, 5))
        last = self._invoice(date(2026, 1, 25))
        middle = self._invoice(date(2026, 11, 1), backdate=datetime(2026, 1, 15, 6, 0))
        self.assertEqual(middle.date, date(2026, 1, 15))
        self.assertEqual(middle.invoice_date, date(2026, 1, 15))
        self.assertTrue(middle.jin_backdated)
        self.assertEqual(middle.create_date, datetime(2026, 1, 15, 6, 0))
        self.assertLess(first.sequence_number, middle.sequence_number)
        self.assertLess(middle.sequence_number, last.sequence_number)

    # 2. receipt: effective date, moves, valuation layer and its date follow the
    # backdate
    def test_receipt_backdated(self):
        backdate = datetime(2026, 2, 10, 4, 30)
        receipt_type = self.env["stock.picking.type"].search(
            [("code", "=", "incoming"), ("company_id", "=", self.env.company.id)],
            limit=1,
        )
        picking = self.env["stock.picking"].create(
            {
                "picking_type_id": receipt_type.id,
                "location_id": self.env.ref("stock.stock_location_suppliers").id,
                "location_dest_id": self.stock_location.id,
                "jin_backdate": backdate,
                "jin_backdate_ref": "OLD-GRN",
                "move_ids": [
                    (
                        0,
                        0,
                        {
                            "name": "BD receipt",
                            "product_id": self.product_stock.id,
                            "product_uom_qty": 5,
                            "product_uom": self.product_stock.uom_id.id,
                            "location_id": self.env.ref(
                                "stock.stock_location_suppliers"
                            ).id,
                            "location_dest_id": self.stock_location.id,
                        },
                    )
                ],
            }
        )
        picking.action_confirm()
        picking.move_ids.quantity = 5
        picking.move_ids.picked = True
        picking._action_done()
        self.assertEqual(picking.state, "done")
        self.assertEqual(picking.date_done, backdate)
        self.assertTrue(picking.jin_backdated)
        self.assertEqual(picking.move_ids.date, backdate)
        self.assertEqual(picking.move_ids.move_line_ids.date, backdate)
        layers = picking.move_ids.stock_valuation_layer_ids
        self.assertTrue(layers)
        self.assertEqual(layers.mapped("create_date"), [backdate] * len(layers))
        if layers.account_move_id:
            self.assertEqual(layers.account_move_id.date, date(2026, 2, 10))

    # 3. sales order backdated before two confirmed ones takes the earliest number;
    #    the delivery of the renamed order follows its new number
    def test_sale_order_reshuffle(self):
        def order(backdate=None):
            vals = {
                "partner_id": self.partner_a.id,
                "order_line": [
                    (0, 0, {"product_id": self.product_stock.id, "product_uom_qty": 1})
                ],
            }
            if backdate:
                vals.update(jin_backdate=backdate, jin_backdate_ref="OLD-SO")
            return self.env["sale.order"].create(vals)

        first, second = order(), order()
        (first | second).action_confirm()
        names_before = sorted((first | second).mapped("name"))
        backdated = order(backdate=datetime(2026, 1, 10, 3, 0))
        backdated.action_confirm()
        self.assertTrue(backdated.jin_backdated)
        self.assertEqual(backdated.date_order, datetime(2026, 1, 10, 3, 0))
        self.assertEqual(backdated.name, names_before[0])
        for so in (first, second, backdated):
            for picking in so.picking_ids:
                self.assertEqual(picking.origin, so.name)
        self.assertTrue(backdated.picking_ids.sudo().jin_backdate)

    # 4. someone outside the group cannot set Backdate To
    def test_group_required(self):
        user = self.env["res.users"].create(
            {
                "name": "No backdate",
                "login": "no_backdate_user",
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("account.group_account_invoice").id,
                            self.env.ref("sales_team.group_sale_salesman").id,
                        ],
                    )
                ],
            }
        )
        so = self.env["sale.order"].create({"partner_id": self.partner_a.id})
        with self.assertRaises(AccessError):
            so.with_user(user).write({"jin_backdate": datetime(2026, 1, 1)})

    # 5. a hash-locked journal is never renumbered, and posting still works
    def test_hash_locked_journal_skipped(self):
        journal = self.company_data["default_journal_sale"]
        journal.restrict_mode_hash_table = True
        first = self._invoice(date(2026, 3, 5))
        last = self._invoice(date(2026, 3, 25))
        names = (first.name, last.name)
        backdated = self._invoice(
            date(2026, 11, 1), backdate=datetime(2026, 3, 15, 6, 0)
        )
        self.assertEqual(backdated.state, "posted")
        self.assertEqual((first.name, last.name), names)
        self.assertGreater(backdated.sequence_number, last.sequence_number)

    # 6. normal, non-backdated records keep their numbers and are not marked
    def test_normal_records_untouched(self):
        first = self._invoice(date(2026, 4, 25))
        second = self._invoice(date(2026, 4, 5))  # earlier date, posted later
        self.assertGreater(second.sequence_number, first.sequence_number)
        self.assertFalse(first.jin_backdated or second.jin_backdated)

    def _backdated_transfer(self, code, qty, backdate):
        picking_type = self.env["stock.picking.type"].search(
            [("code", "=", code), ("company_id", "=", self.env.company.id)], limit=1
        )
        outside = self.env.ref(
            "stock.stock_location_suppliers"
            if code == "incoming"
            else "stock.stock_location_customers"
        )
        src, dest = (
            (outside, self.stock_location)
            if code == "incoming"
            else (self.stock_location, outside)
        )
        picking = self.env["stock.picking"].create(
            {
                "picking_type_id": picking_type.id,
                "location_id": src.id,
                "location_dest_id": dest.id,
                "jin_backdate": backdate,
                "jin_backdate_ref": f"OLD-{code}",
                "move_ids": [
                    (
                        0,
                        0,
                        {
                            "name": f"BD {code}",
                            "product_id": self.product_stock.id,
                            "product_uom_qty": qty,
                            "product_uom": self.product_stock.uom_id.id,
                            "location_id": src.id,
                            "location_dest_id": dest.id,
                        },
                    )
                ],
            }
        )
        picking.action_confirm()
        picking.move_ids.quantity = qty
        picking.move_ids.picked = True
        picking._action_done()
        return picking

    # saving Backdate To on a quotation backdates it straight away and renumbers
    def test_quotation_backdated_on_save(self):
        first = self.env["sale.order"].create({"partner_id": self.partner_a.id})
        first.date_order = datetime(2026, 8, 5, 6, 0)
        later = self.env["sale.order"].create({"partner_id": self.partner_a.id})
        later.date_order = datetime(2026, 8, 25, 6, 0)
        quote = self.env["sale.order"].create({"partner_id": self.partner_a.id})
        names = (first.name, later.name, quote.name)
        real_created = quote.create_date
        quote.write(
            {
                "jin_backdate": datetime(2026, 8, 20, 6, 0),  # draft, not confirmed
                "jin_backdate_ref": "OLD-Q-0038",
            }
        )
        self.assertTrue(quote.jin_backdated)
        self.assertEqual(quote.create_date, datetime(2026, 8, 20, 6, 0))
        self.assertEqual(quote.date_order, datetime(2026, 8, 20, 6, 0))
        self.assertEqual(quote.jin_backdate_entered_on, real_created)
        self.assertEqual((first.name, quote.name, later.name), names)

    # a backdated delivery cannot take stock that was not there on that date
    def test_backdated_delivery_needs_stock_on_that_date(self):
        self._backdated_transfer("incoming", 8, datetime(2026, 4, 1, 6, 0))
        self._backdated_transfer("incoming", 5, datetime(2026, 4, 20, 6, 0))  # 13 today
        with self.assertRaisesRegex(UserError, "8.0 available, 10.0 needed"):
            self._backdated_transfer("outgoing", 10, datetime(2026, 4, 10, 6, 0))

    # ...and cannot make a later day negative
    def test_backdated_delivery_cannot_make_later_stock_negative(self):
        self._backdated_transfer("incoming", 10, datetime(2026, 4, 1, 6, 0))
        self._backdated_transfer("outgoing", 5, datetime(2026, 4, 20, 6, 0))
        with self.assertRaisesRegex(UserError, "negative on 20/04/2026"):
            self._backdated_transfer("outgoing", 8, datetime(2026, 4, 10, 6, 0))
        # within the limit it is fine: 10 - 4 = 6 on 10/04, 6 - 5 = 1 on 20/04
        picking = self._backdated_transfer("outgoing", 4, datetime(2026, 4, 10, 6, 0))
        self.assertEqual(picking.state, "done")

    # Backdate Reference is mandatory when Backdate To is set
    def test_backdate_reference_required(self):
        so = self.env["sale.order"].create({"partner_id": self.partner_a.id})
        with (
            self.assertRaisesRegex(ValidationError, "Backdate Reference is required"),
            self.env.cr.savepoint(),
        ):
            so.write({"jin_backdate": datetime(2026, 9, 1, 6, 0)})
        so.write(
            {
                "jin_backdate": datetime(2026, 9, 1, 6, 0),
                "jin_backdate_ref": "DMS/SO/1234",
            }
        )
        self.assertTrue(so.jin_backdated)
        # the delivery created on confirmation inherits backdate and reference
        so.order_line = [
            (0, 0, {"product_id": self.product_stock.id, "product_uom_qty": 1})
        ]
        so.action_confirm()
        self.assertEqual(so.picking_ids.sudo().jin_backdate_ref, "DMS/SO/1234")

    # nothing before the company's "Backdating Allowed From" date, in Sri Lanka time
    def test_earliest_backdate_sri_lanka_time(self):
        self.env.company.jin_backdate_from = date(2026, 8, 1)
        so = self.env["sale.order"].create(
            {"partner_id": self.partner_a.id, "jin_backdate_ref": "OLD-SO"}
        )
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            # 31/07 17:00 UTC = 31/07 22:30 in Colombo: still July
            so.jin_backdate = datetime(2026, 7, 31, 17, 0)
            so.flush_recordset()
        # 31/07 19:00 UTC = 01/08 00:30 in Colombo: allowed
        so.jin_backdate = datetime(2026, 7, 31, 19, 0)
        so.flush_recordset()
        self.assertTrue(so.jin_backdate)

    # only dates before the day the record was entered are allowed (yesterday at the
    # latest)
    def test_backdate_must_be_before_entry_day(self):
        so = self.env["sale.order"].create(
            {"partner_id": self.partner_a.id, "jin_backdate_ref": "OLD-SO"}
        )
        for value in (
            fields.Datetime.now(),
            fields.Datetime.add(fields.Datetime.now(), days=2),
        ):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                so.jin_backdate = value
                so.flush_recordset()
        so.jin_backdate = fields.Datetime.subtract(fields.Datetime.now(), days=1)
        so.flush_recordset()
        self.assertTrue(so.jin_backdate)

    # 13. an entry posted by writing its state (server actions such as the consignment's
    # Vendor Dispatch) is backdated like one posted with Post
    def test_entry_posted_by_state_write_backdated(self):
        backdate = datetime(2026, 3, 10, 5, 0)
        journal = self.company_data["default_journal_misc"]
        account = self.company_data["default_account_revenue"]
        move = self.env["account.move"].create(
            {
                "move_type": "entry",
                "journal_id": journal.id,
                "date": date(2026, 11, 20),
                "jin_backdate": backdate,
                "jin_backdate_ref": "OLD-VD",
                "line_ids": [
                    (0, 0, {"account_id": account.id, "debit": 50.0}),
                    (0, 0, {"account_id": account.id, "credit": 50.0}),
                ],
            }
        )
        move.write({"state": "posted"})
        self.assertEqual(move.state, "posted")
        self.assertEqual(move.date, date(2026, 3, 10))
        self.assertTrue(move.jin_backdated)
        self.assertEqual(move.create_date, backdate)

    # 14. Custom Duty (Custom Clearance) of a backdated consignment: its entry
    # (created_from_consignment_1) takes the backdate and the stored exchange rate is
    # the one valid on the backdate, not today's (bug sheet Imports row 39)
    def test_custom_clearance_of_backdated_consignment(self):
        backdate = datetime(2026, 3, 10, 5, 0)
        currency = self.currency_data["currency"]
        custom_currency = self.env["custom_currency"].create(
            {
                "name": "BD custom currency",
                "iso_currency_code": "BDC",
                "active": True,
                "accounting_active": True,
                "accounting_currency_id": currency.id,
            }
        )
        rates = self.env["custom_currency_rate"]
        for start, end, rate in (
            (date(2026, 3, 1), date(2026, 3, 31), 325.0),
            (fields.Date.today(), fields.Date.today(), 326.0),
        ):
            rates.create(
                {
                    "name": f"BD rate {rate}",
                    "active": True,
                    "custom_currency_id": custom_currency.id,
                    "start_date": start,
                    "end_date": end,
                    "rate": rate,
                }
            )
        consignment = self.env["consignment_header"].create(
            {
                "name": "BD-CON-1",
                "accounting_currency_id": currency.id,
                "jin_backdate": backdate,
                "jin_backdate_ref": "OLD-CON",
            }
        )
        # what the Custom Duty action stores
        consignment.write({"custom_clearance_exchange_rate": 326.0})
        self.assertEqual(consignment.custom_clearance_exchange_rate, 325.0)

        journal = self.company_data["default_journal_misc"]
        account = self.company_data["default_account_revenue"]
        move = self.env["account.move"].create(
            {
                "move_type": "entry",
                "journal_id": journal.id,
                "date": fields.Date.today(),
                "created_from_consignment_1": consignment.id,
                "line_ids": [
                    (0, 0, {"account_id": account.id, "debit": 70.0}),
                    (0, 0, {"account_id": account.id, "credit": 70.0}),
                ],
            }
        )
        self.assertEqual(move.jin_backdate, backdate)
        move.write({"state": "posted"})
        self.assertEqual(move.date, date(2026, 3, 10))
        self.assertTrue(move.jin_backdated)
