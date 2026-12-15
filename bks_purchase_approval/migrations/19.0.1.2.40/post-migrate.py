# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

_logger = logging.getLogger(__name__)

_ASSIGN_FROM_GROUPS = (
    "account.group_account_invoice",
    "account.group_account_manager",
    "purchase_request_tier_validation.group_responsable_achats",
)


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    bill_group = env.ref(
        "bks_purchase_approval.group_bks_create_vendor_bill",
        raise_if_not_found=False,
    )
    if not bill_group:
        return
    users = env["res.users"].search([("share", "=", False), ("active", "=", True)])
    eligible = users.filtered(
        lambda user: any(user.has_group(xmlid) for xmlid in _ASSIGN_FROM_GROUPS)
    )
    if eligible:
        bill_group.write({"user_ids": [(4, uid) for uid in eligible.ids]})
        _logger.info(
            "bks_purchase_approval 19.0.1.2.40: groupe créer facture BDC "
            "attribué à %s utilisateur(s).",
            len(eligible),
        )