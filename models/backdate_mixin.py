from collections import defaultdict

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

GROUP = 'Jinasena_Back_Date_Entries.group_back_date_entries'
CTX_KEY = 'jin_backdate'
SRI_LANKA = pytz.timezone('Asia/Colombo')


def ctx_backdate(env):
    """The backdate carried in the context (a datetime string), as a datetime or False."""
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
    records.invalidate_recordset(['create_date'])


class BackdateMixin(models.AbstractModel):
    _name = 'jin.backdate.mixin'
    _description = 'Back Date Entries'

    jin_backdate = fields.Datetime(
        string='Backdate To', copy=False, groups=GROUP,
        help='Set a past date before confirming, posting or validating. That date becomes the '
             'document date, the stock and valuation date and the created date, and the '
             'record is marked Backdated.')
    jin_backdated = fields.Boolean(string='Backdated', copy=False, readonly=True, index=True)
    jin_backdate_user_id = fields.Many2one('res.users', string='Backdated By', copy=False, readonly=True)
    jin_backdate_entered_on = fields.Datetime(string='Really Entered On', copy=False, readonly=True)
    # Computed, not related: the abstract mixin has no company_id of its own, and a
    # related field on it fails registry setup ("Field company_id ... does not exist").
    jin_backdate_from = fields.Date(string='Backdating Allowed From',
                                    compute='_compute_jin_backdate_from')

    @api.depends_context('company')
    def _compute_jin_backdate_from(self):
        for record in self:
            company = record['company_id'] if 'company_id' in record._fields else False
            record.jin_backdate_from = (company or self.env.company).jin_backdate_from

    def _jin_backdate_limit_date(self):
        """The day the record was really entered; Backdate To must be before it."""
        self.ensure_one()
        entered = self.jin_backdate_entered_on or self.create_date or fields.Datetime.now()
        return fields.Date.context_today(self, timestamp=entered)

    @api.constrains('jin_backdate')
    def _jin_check_backdate(self):
        for record in self.sudo():
            if not record.jin_backdate:
                continue
            earliest = (record.company_id or self.env.company).jin_backdate_from
            day_in_sri_lanka = pytz.utc.localize(record.jin_backdate).astimezone(SRI_LANKA).date()
            if earliest and day_in_sri_lanka < earliest:
                raise ValidationError(_(
                    'Backdate To cannot be before %(earliest)s (Sri Lanka time), the earliest '
                    'backdating date set on the company.', earliest=earliest.strftime('%d/%m/%Y')))
            limit = record._jin_backdate_limit_date()
            if fields.Date.context_today(record, timestamp=record.jin_backdate) >= limit:
                raise ValidationError(_(
                    'Backdate To must be before %(day)s, the day this record was entered. '
                    'Pick %(yesterday)s or earlier.',
                    day=limit, yesterday=fields.Date.subtract(limit, days=1)))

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
        if new:
            new.sudo().write({
                'jin_backdated': True,
                'jin_backdate_user_id': self.env.uid,
                'jin_backdate_entered_on': fields.Datetime.now(),
            })
        set_create_date(self, value)
        if hasattr(self, 'message_post'):
            entered = fields.Datetime.context_timestamp(self, fields.Datetime.now())
            shown = fields.Datetime.context_timestamp(self, value)
            for record in new:
                record.message_post(body=_(
                    'Backdated to %(date)s by %(user)s. Really entered on %(now)s.',
                    date=shown.strftime('%Y-%m-%d %H:%M'), user=self.env.user.name,
                    now=entered.strftime('%Y-%m-%d %H:%M')))

    def _jin_propagate_backdate(self, records, value):
        """Hand the backdate down to documents created from this one (deliveries, bills)."""
        todo = records.filtered(lambda r: not r.sudo().jin_backdate)
        if todo and value:
            todo.sudo().write({'jin_backdate': value})
