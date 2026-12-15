# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    payments = env["account.payment"].search([("bks_pay_reference", "=", False)])
    updated = 0
    for pay in payments:
        ref = False
        if pay.name and str(pay.name).startswith("PAY"):
            ref = pay.name
        elif pay.payment_reference and str(pay.payment_reference).startswith("PAY"):
            ref = pay.payment_reference
        if ref:
            pay.with_context(skip_validation_check=True).write({"bks_pay_reference": ref})
            updated += 1
    if updated:
        _logger.info(
            "account_payment_tier_validation 19.0.1.0.43: "
            "numéro PAY conservé pour %s paiement(s).",
            updated,
        )