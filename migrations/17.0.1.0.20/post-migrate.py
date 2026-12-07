"""Stock valuation texts ("<number> - <product>") made before 17.0.1.0.20 kept the old
number when the document was renumbered. Put the document's current number back in."""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)
SEP = " - "


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {"active_test": False})
    moves = env["account.move"].search(
        [("stock_move_id", "!=", False), ("ref", "like", SEP)]
    )
    fixed = 0
    for move in moves:
        current = move.stock_move_id.reference
        old = (move.ref or "").split(SEP, 1)[0]
        if not current or not old or old == current or "/" not in old:
            continue
        try:
            with cr.savepoint():
                move.ref = current + move.ref[len(old) :]
                for line in move.line_ids.filtered(
                    lambda l, old=old: (l.name or "").startswith(old + SEP)
                ):
                    line.name = current + line.name[len(old) :]
                for layer in move.stock_valuation_layer_ids.filtered(
                    lambda l, old=old: (l.description or "").startswith(old + SEP)
                ):
                    layer.description = current + layer.description[len(old) :]
            fixed += 1
        except Exception:
            _logger.exception(
                "Back Date Entries: could not fix the reference of %s", move.name
            )
    _logger.info(
        "Back Date Entries: %s valuation entries now show the current number", fixed
    )
