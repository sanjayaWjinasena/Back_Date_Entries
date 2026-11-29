import datetime
import logging
import re

from odoo import _, api, models

_logger = logging.getLogger(__name__)

NUMBERED = re.compile(r"^(.*?)(\d+)$")

# Texts Odoo builds as "<document number> - <product>" when it values stock (journal
# entry
# reference, journal item label, valuation layer description). They follow a
# renumbering.
PREFIX_TARGETS = (
    ("account.move", "ref"),
    ("account.move.line", "name"),
    ("stock.valuation.layer", "description"),
)
PREFIX_SEP = " - "


def _like_escape(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


FAR_FUTURE = datetime.datetime.max


def _number(record):
    match = NUMBERED.match(record.name or "")
    return int(match.group(2)) if match else 0


def _as_datetime(value):
    if not value:
        return FAR_FUTURE
    if isinstance(value, datetime.datetime):
        return value
    return datetime.datetime.combine(value, datetime.time.min)


class BackdateResequence(models.AbstractModel):
    """Put numbers back into date order after a backdated record lands between
    others."""

    _name = "jin.backdate.resequence"
    _description = "Back Date Entries: renumbering"

    # ------------------------------------------------------------------ accounting
    @api.model
    def _jin_resequence_moves(self, moves):
        """Renumber posted journal entries into date order. Never blocks the posting."""
        try:
            with self.env.cr.savepoint():
                self._jin_resequence_moves_inner(moves)
        except Exception as error:
            _logger.exception("Back Date Entries: journal renumbering failed")
            self._jin_note(moves.sudo(), _("Numbers were not reordered: %s", error))

    @api.model
    def _jin_resequence_moves_inner(self, moves):
        """Give the existing numbers of the series back out in date order.

        Same steps as Odoo's Resequence wizard (temporary "/" names, flush, final
        names),
        done directly: creating the wizard from code left its required First New
        Sequence
        empty and broke transfer validation.
        """
        Move = self.env["account.move"].sudo()
        moves = moves.sudo().filtered(
            lambda m: m.state == "posted" and m.sequence_prefix
        )
        done = set()
        for move in moves.sorted("date"):
            key = (move.journal_id.id, move.sequence_prefix)
            if key in done:
                continue
            done.add(key)
            group = moves.filtered(
                lambda m, key=key: (m.journal_id.id, m.sequence_prefix) == key
            )
            if move.journal_id.restrict_mode_hash_table:
                self._jin_note(
                    group,
                    _(
                        "Not renumbered: journal %s is locked with a hash, so its "
                        "numbers cannot change.",
                        move.journal_id.display_name,
                    ),
                )
                continue
            domain = [
                ("journal_id", "=", key[0]),
                ("sequence_prefix", "=", key[1]),
                ("state", "=", "posted"),
            ]
            later = Move.search(domain + [("date", ">=", min(group.mapped("date")))])
            if len(later) < 2:
                continue
            first_number = min(later.mapped("sequence_number"))
            pool = Move.search(domain + [("sequence_number", ">=", first_number)])
            by_number = pool.sorted(lambda m: (m.sequence_number, m.id))
            by_date = pool.sorted(lambda m: (m.date, m.sequence_number, m.id))
            if by_number.ids == by_date.ids:
                continue
            old_names = {m.id: m.name for m in pool}
            names = by_number.mapped("name")
            new_names = {
                m.id: n for m, n in zip(by_date, names, strict=True) if m.name != n
            }
            changed = pool.filtered(lambda m, new_names=new_names: m.id in new_names)
            try:
                with self.env.cr.savepoint():
                    changed.name = "/"
                    changed.flush_recordset(["name"])
                    for move in changed:
                        move.name = new_names[move.id]
                    changed.flush_recordset()
            except Exception as error:  # noqa: BLE001
                self._jin_note(group, _("Numbers were not reordered: %s", error))
                continue
            self._jin_note_renames(changed, old_names)

    # ------------------------------------------------------------------ other documents
    @api.model
    def _jin_reshuffle(
        self,
        records,
        date_of,
        scope_fields=("company_id",),
        origin_targets=(),
        number_field="name",
    ):
        """Renumber into date order. Never blocks the save / confirmation /
        validation."""
        if not records:
            return
        try:
            with self.env.cr.savepoint():
                self._jin_reshuffle_inner(
                    records, date_of, scope_fields, origin_targets, number_field
                )
        except Exception as error:
            _logger.exception("Back Date Entries: renumbering %s failed", records._name)
            self._jin_note(records.sudo(), _("Numbers were not reordered: %s", error))

    @api.model
    def _jin_reshuffle_inner(
        self,
        records,
        date_of,
        scope_fields=("company_id",),
        origin_targets=(),
        number_field="name",
    ):
        """Give the numbers of records from the backdate onwards back out in date order.

        :param records: the backdated records just confirmed / validated
        :param date_of: function(record) -> date or datetime used for the order
        :param scope_fields: many2one fields that must match (same sequence)
        :param origin_targets: (model, char field) pairs holding exact copies of the
        number
        :param number_field: the char field holding the number (name, ticket_ref, ...)
        """
        if not records:
            return
        fname = number_field
        Model = self.env[records._name].sudo()

        def num(r):
            m = NUMBERED.match(r[fname] or "")
            return int(m.group(2)) if m else 0

        done = set()
        for record in records.sudo():
            match = NUMBERED.match(record[fname] or "")
            if not match:
                continue
            prefix, digits = match.group(1), match.group(2)
            key = (prefix, len(digits)) + tuple(record[f].id for f in scope_fields)
            if key in done:
                continue
            done.add(key)

            like = (
                prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                + "%"
            )
            domain = [(fname, "=like", like)] + [
                (f, "=", record[f].id) for f in scope_fields
            ]

            size = len(digits)

            def same_series(r, prefix=prefix, size=size):
                m = NUMBERED.match(r[fname] or "")
                return bool(m) and m.group(1) == prefix and len(m.group(2)) == size

            series = (
                Model.with_context(active_test=False)
                .search(domain)
                .filtered(same_series)
            )
            mine = series.filtered(lambda r: r.id in records.ids)
            start = min((_as_datetime(date_of(r)) for r in mine), default=FAR_FUTURE)
            later = series.filtered(
                lambda r, start=start: _as_datetime(date_of(r)) >= start
            )
            if len(later) < 2:
                continue
            first_number = min(num(r) for r in later)
            pool = series.filtered(
                lambda r, first_number=first_number: num(r) >= first_number
            )
            by_number = pool.sorted(lambda r: (num(r), r.id))
            by_date = pool.sorted(lambda r: (_as_datetime(date_of(r)), num(r), r.id))
            if by_number.ids == by_date.ids:
                continue

            names = by_number.mapped(fname)
            new_names = {
                r.id: n for r, n in zip(by_date, names, strict=True) if r[fname] != n
            }
            old_names = {r.id: r[fname] for r in pool}
            changed = pool.filtered(lambda r, new_names=new_names: r.id in new_names)

            # Find the exact copies first, so a chain like A->B, B->C is not applied
            # twice.
            copies = self._jin_reshuffle_copies(
                changed, old_names, new_names, origin_targets
            )
            prefixed = self._jin_reshuffle_prefixed(changed, old_names, new_names)

            # Two steps through temporary numbers, so unique constraints never clash.
            for record_changed in changed:
                record_changed[fname] = (
                    f"{old_names[record_changed.id]}~{record_changed.id}"
                )
            changed.flush_recordset([fname])
            for record_changed in changed:
                record_changed[fname] = new_names[record_changed.id]
            for hits, field_name, new in copies:
                hits.write({field_name: new})
            for hits, field_name, old, new in prefixed:
                for hit in hits:
                    hit[field_name] = new + hit[field_name][len(old) :]
            self._jin_note_renames(changed, old_names, fname)

    def _jin_reshuffle_copies(self, changed, old_names, new_names, origin_targets):
        """Part of _jin_reshuffle_inner: records holding an exact copy of a number."""
        copies = []
        for record_changed in changed:
            old = old_names[record_changed.id]
            for model_name, field_name in origin_targets:
                if (
                    model_name not in self.env
                    or field_name not in self.env[model_name]._fields
                ):
                    continue
                hits = (
                    self.env[model_name]
                    .sudo()
                    .with_context(active_test=False)
                    .search([(field_name, "=", old)])
                )
                if hits:
                    copies.append((hits, field_name, new_names[record_changed.id]))
        return copies

    def _jin_reshuffle_prefixed(self, changed, old_names, new_names):
        """Part of _jin_reshuffle_inner: records whose text starts with a number."""
        prefixed = []
        for record_changed in changed:
            old = old_names[record_changed.id]
            for model_name, field_name in PREFIX_TARGETS:
                if model_name not in self.env:
                    continue
                hits = (
                    self.env[model_name]
                    .sudo()
                    .with_context(active_test=False)
                    .search(
                        [(field_name, "=like", _like_escape(old + PREFIX_SEP) + "%")]
                    )
                )
                if hits:
                    prefixed.append(
                        (hits, field_name, old, new_names[record_changed.id])
                    )
        return prefixed

    # ------------------------------------------------------------------ notes
    @api.model
    def _jin_note(self, records, body):
        for record in records:
            if hasattr(record, "message_post"):
                record.message_post(body=body)
            else:
                _logger.info("%s %s: %s", record._name, record.id, body)

    @api.model
    def _jin_note_renames(self, records, old_names, fname="name"):
        for record in records:
            old = old_names.get(record.id)
            if old and old != record[fname]:
                self._jin_note(
                    record,
                    _(
                        "Renumbered from %(old)s to %(new)s so the numbers follow "
                        "the dates (Back Date Entries).",
                        old=old,
                        new=record[fname],
                    ),
                )
