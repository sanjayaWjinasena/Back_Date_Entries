/** @odoo-module **/
// Date picker for "Backdate To": only days from the company's "Backdating Allowed From"
// date up to yesterday can be clicked. Odoo's max_date option only knows "today", so the
// limits are set here. The view must also contain the (invisible) jin_backdate_from field.
import { registry } from "@web/core/registry";
import { today } from "@web/core/l10n/dates";
import { DateTimeField, dateTimeField } from "@web/views/fields/datetime/datetime_field";

export class BackdateField extends DateTimeField {
    parseLimitDate(value) {
        if (value === "yesterday") {
            return today().minus({ days: 1 }).endOf("day");
        }
        if (value === "company_from") {
            const earliest = this.props.record.data.jin_backdate_from;
            return earliest ? earliest.startOf("day") : false;
        }
        return super.parseLimitDate(value);
    }
}

export const backdateField = {
    ...dateTimeField,
    component: BackdateField,
    extractProps: (...args) => ({
        ...dateTimeField.extractProps(...args),
        maxDate: "yesterday",
        minDate: "company_from",
    }),
};

registry.category("fields").add("jin_backdate", backdateField);
