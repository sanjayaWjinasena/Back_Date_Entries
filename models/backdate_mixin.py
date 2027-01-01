from collections import defaultdict

import pytz
from lxml import etree

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

GROUP = "Jinasena_Back_Date_Entries.group_back_date_entries"
CTX_KEY = "jin_backdate"
CTX_REF = "jin_backdate_ref"
SRI_LANKA = pytz.timezone("Asia/Colombo")


def ctx_backdate(env):
    """The backdate carried in the context (a datetime string), as a datetime or
    False."""
    value = env.context.get(CTX_KEY)
    return fields.Datetime.to_datetime(value) if value else False


def to_ctx(value):
    return fields.Datetime.to_string(value)


def set_create_date(records, value):
    """Write the magic create_date field, which the ORM never writes."""
    if not records or not value:
        return
    records.flush_recordset()
    records.env.cr.execute(
        f'UPDATE "{records._table}" SET create_date = %s WHERE id IN %s',
        (value, tuple(records.ids)),
    )
    records.invalidate_recordset(["create_date"])


class BackdateMixin(models.AbstractModel):
    _name = "jin.backdate.mixin"
    _description = "Back Date Entries"

    jin_backdate = fields.Datetime(
        string="Backdate To",
        copy=False,
        groups=GROUP,
        help="Set a past date before confirming, posting or validating. "
        "That date becomes the "
        "document date, the stock and valuation date and the created date, and the "
        "record is marked Backdated.",
    )
    jin_backdate_ref = fields.Char(
        string="Backdate Reference",
        copy=False,
        index="trigram",
        help="Reference or sequence number of this transaction in the old "
        "ERP. Required when "
        "Backdate To is set.",
    )
    jin_backdated = fields.Boolean(
        string="Backdated", copy=False, readonly=True, index=True
    )
    jin_backdate_user_id = fields.Many2one(
        "res.users", string="Backdated By", copy=False, readonly=True
    )
    jin_backdate_entered_on = fields.Datetime(
        string="Backdated From",
        copy=False,
        readonly=True,
        help="The date and time this record was actually created, before "
        "it was backdated.",
    )
    # Computed, not related: the abstract mixin has no company_id of its own, and a
    # related field on it fails registry setup ("Field company_id ... does not exist").
    jin_backdate_from = fields.Date(
        string="Backdating Allowed From", compute="_compute_jin_backdate_from"
    )

    @api.model
    def get_view(self, view_id=None, view_type="form", **options):
        """Backdate To is required only while it can be edited (user: repair fix, .31).

        Other modules lock whole forms in their _get_view (Fix-repair: repair
        quotations and transfers, locked tickets) by extending every field's
        readonly. A required Backdate To that is readonly cannot be filled and
        blocks saving, so its required is rebuilt here from the final readonly:
        get_view runs after every _get_view override, whatever the module order.
        """
        result = super().get_view(view_id, view_type, **options)
        if 'name="jin_backdate"' not in result.get("arch", ""):
            return result
        node = etree.fromstring(result["arch"])
        fields_ = node.xpath(
            "//field[@name='jin_backdate'][@readonly][@required][not(ancestor::field)]"
        )
        for field in fields_:
            required = field.get("required")
            if required in ("0", "False", "false"):
                continue
            editable = f"not ({field.get('readonly')})"
            field.set(
                "required",
                editable
                if required in ("1", "True", "true")
                else f"({required}) and {editable}",
            )
        if fields_:
            result["arch"] = etree.tostring(node, encoding="unicode")
        return result

    @api.depends_context("company")
    def _compute_jin_backdate_from(self):
        for record in self:
            record.jin_backdate_from = record._jin_company().jin_backdate_from

    def _jin_company(self):
        """The record's company. Purchase / material requests have no company_id
        field."""
        for fname in ("company_id", "accounting_company_id"):
            if fname in self._fields and self[:1][fname]:
                return self[:1][fname]
        return self.env.company

    def _jin_backdate_limit_date(self):
        """The day the record was really entered; Backdate To must be before it."""
        self.ensure_one()
        entered = (
            self.jin_backdate_entered_on or self.create_date or fields.Datetime.now()
        )
        return fields.Date.context_today(self, timestamp=entered)

    @api.constrains("jin_backdate", "jin_backdate_ref")
    def _jin_check_backdate(self):
        for record in self.sudo():
            if not record.jin_backdate:
                continue
            if not (record.jin_backdate_ref or "").strip():
                raise ValidationError(
                    _(
                        "Backdate Reference is required when Backdate To is set: "
                        "enter the old ERP "
                        "reference or sequence number of this transaction."
                    )
                )
            earliest = record._jin_company().jin_backdate_from
            day_in_sri_lanka = (
                pytz.utc.localize(record.jin_backdate).astimezone(SRI_LANKA).date()
            )
            if earliest and day_in_sri_lanka < earliest:
                raise ValidationError(
                    _(
                        "Backdate To cannot be before %(earliest)s (Sri Lanka time), "
                        "the earliest "
                        "backdating date set on the company.",
                        earliest=earliest.strftime("%d/%m/%Y"),
                    )
                )
            limit = record._jin_backdate_limit_date()
            if (
                fields.Date.context_today(record, timestamp=record.jin_backdate)
                >= limit
            ):
                raise ValidationError(
                    _(
                        "Backdate To must be before %(day)s, the day this record was "
                        "entered. "
                        "Pick %(yesterday)s or earlier.",
                        day=limit,
                        yesterday=fields.Date.subtract(limit, days=1),
                    )
                )

    def _jin_backdate_value(self):
        """The record's own backdate, else the one carried in the context."""
        self.ensure_one()
        return self.sudo().jin_backdate or ctx_backdate(self.env)

    def _jin_group_by_backdate(self):
        """Split self into (records without a backdate, {datetime: records})."""
        plain = self.browse()
        groups = defaultdict(self.browse)
        for record in self:
            value = record._jin_backdate_value()
            if value:
                groups[value] |= record
            else:
                plain |= record
        return plain, groups

    def _jin_local_date(self, value):
        return fields.Date.context_today(self, timestamp=value)

    def _jin_mark_backdated(self, value):
        """Flag the records, move their created date and leave a chatter note."""
        if not self or not value:
            return
        new = self.filtered(lambda r: not r.jin_backdated)
        for record in new:
            # Keep the real creation time before create_date is overwritten below.
            record.sudo().write(
                {
                    "jin_backdated": True,
                    "jin_backdate_user_id": self.env.uid,
                    "jin_backdate_entered_on": record.create_date
                    or fields.Datetime.now(),
                }
            )
        set_create_date(self, value)
        if hasattr(self, "message_post"):
            shown = fields.Datetime.context_timestamp(self, value)
            for record in new:
                actual = fields.Datetime.context_timestamp(
                    record, record.jin_backdate_entered_on
                )
                record.message_post(
                    body=_(
                        "Backdated to %(date)s by %(user)s. Actually created on "
                        "%(actual)s.",
                        date=shown.strftime("%d/%m/%Y %H:%M"),
                        user=self.env.user.name,
                        actual=actual.strftime("%d/%m/%Y %H:%M"),
                    )
                )

    # ------------------------------------------------------------------ apply on save
    # Paths (field or field.field) to a document whose backdate a record inherits, e.g.
    # a
    # repair created from a backdated helpdesk ticket ('ticket_id'), or a sales order
    # made
    # from that ticket's field-service task ('task_id.helpdesk_ticket_id').
    _jin_backdate_parents = ()

    def _jin_backdate_parent(self):
        """The first backdated parent document found on the parent paths, else False."""
        self.ensure_one()
        for path in self._jin_backdate_parents:
            target = self.sudo()
            for part in path.split("."):
                if not target or part not in target._fields:
                    target = False
                    break
                target = target[part][:1]
            if target and "jin_backdate" in target._fields and target.jin_backdate:
                return target
        return False

    def _jin_inherit_parent_backdate(self):
        chosen = ctx_backdate(self.env)  # entered in a popup (Return, Reverse...)
        chosen_ref = self.env.context.get(CTX_REF)
        for record in self.filtered(lambda r: not r.sudo().jin_backdate):
            parent = record._jin_backdate_parent()
            if not parent:
                continue
            if chosen:
                record.sudo().write(
                    {
                        "jin_backdate": chosen,
                        "jin_backdate_ref": chosen_ref or parent.jin_backdate_ref,
                    }
                )
            else:
                parent._jin_propagate_backdate(record, parent.jin_backdate)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if self._jin_backdate_parents:
            records._jin_inherit_parent_backdate()
        todo = records.filtered(lambda r: r.sudo().jin_backdate and not r.jin_backdated)
        if todo:
            todo._jin_backdate_now()
        return records

    def write(self, vals):
        res = super().write(vals)
        if vals.get("jin_backdate"):
            self._jin_backdate_now()
        elif self._jin_backdate_parents and any(
            path.split(".")[0] in vals for path in self._jin_backdate_parents
        ):
            # Linked to a backdated document after creation (e.g. a return stamped with
            # its helpdesk ticket by the return wizard).
            self._jin_inherit_parent_backdate()
        return res

    def _jin_backdate_now(self):
        """Backdate as soon as Backdate To is saved.

        Overridden by documents that get their number when they are created (sales and
        purchase orders, transfers, manufacturing orders, repairs): their created date,
        document date and number follow the backdate straight away. Journal entries,
        scrap
        and inventory counts get their number or date later, so they keep doing it when
        they are posted / validated / applied.
        """
        return

    def _jin_propagate_backdate(self, records, value):
        """Hand the backdate down to documents created from this one (deliveries,
        bills)."""
        todo = records.filtered(lambda r: not r.sudo().jin_backdate)
        if todo and value:
            # The reference goes along, so documents created automatically never ask for
            # one.
            todo.sudo().write(
                {
                    "jin_backdate": value,
                    "jin_backdate_ref": self.sudo().jin_backdate_ref,
                }
            )
