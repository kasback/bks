# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    action = env.ref("purchase.action_accrued_expense_entry", raise_if_not_found=False)
    if not action:
        return
    action.sudo().write({"binding_model_id": False})
    action.sudo().unlink()
    _logger.info(
        "bks_purchase_approval 19.0.1.2.41: action charges à payer retirée."
    )