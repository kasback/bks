# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).


def migrate(cr, version):
    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    charge = env.ref("account_payment_tier_validation.group_bks_charge_reglement")
    invoice_pay = env.ref("account_payment_tier_validation.group_bks_invoice_pay")
    charge.write({"implied_ids": [(3, invoice_pay.id)]})