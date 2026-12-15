# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    request_group = env.ref(
        "account_move_tier_validation.group_bks_invoice_request_validation",
        raise_if_not_found=False,
    )
    duplicate_group = env.ref(
        "account_move_tier_validation.group_bks_invoice_duplicate",
        raise_if_not_found=False,
    )
    if not (request_group and duplicate_group):
        return
    users = env["res.users"].search([("share", "=", False), ("active", "=", True)])
    invoice_users = users.filtered(
        lambda user: user.has_group("account.group_account_invoice")
    )
    if invoice_users:
        request_group.write({"user_ids": [(4, uid) for uid in invoice_users.ids]})
        duplicate_group.write({"user_ids": [(4, uid) for uid in invoice_users.ids]})
        _logger.info(
            "account_move_tier_validation 19.0.1.0.7: demande validation / "
            "duplication factures attribué à %s utilisateur(s).",
            len(invoice_users),
        )