/** @odoo-module **/
// Date picker for "Backdate To": only days before today can be clicked.
// Odoo's max_date option only knows "today", so the limit is set here.
import { registry } from "@web/core/registry";
import { today } from "@web/core/l10n/dates";
import { DateTimeField, dateTimeField } from "@web/views/fields/datetime/datetime_field";

export class BackdateField extends DateTimeField {
    parseLimitDate(value) {
        if (value === "yesterday") {
            return today().minus({ days: 1 }).endOf("day");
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
    }),
};

registry.category("fields").add("jin_backdate", backdateField);
