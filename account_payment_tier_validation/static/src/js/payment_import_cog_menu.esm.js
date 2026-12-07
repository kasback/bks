/** @odoo-module **/

import { importRecordsItem } from "@base_import/import_records/import_records";
import { user } from "@web/core/user";
import { exprToBoolean } from "@web/core/utils/strings";

const PAYMENT_IMPORT_GROUP =
    "account_payment_tier_validation.group_bks_payment_import";

const defaultIsDisplayed = importRecordsItem.isDisplayed;

importRecordsItem.isDisplayed = ({ config, isSmall }) => {
    if (config.resModel !== "account.payment") {
        return defaultIsDisplayed({ config, isSmall });
    }
    if (
        isSmall ||
        config.actionType !== "ir.actions.act_window" ||
        !["kanban", "list"].includes(config.viewType) ||
        !exprToBoolean(config.viewArch.getAttribute("import"), true)
    ) {
        return false;
    }
    return user.hasGroup(PAYMENT_IMPORT_GROUP);
};