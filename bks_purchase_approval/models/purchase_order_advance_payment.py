# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models


class PurchaseOrderAdvancePayment(models.TransientModel):
    _inherit = "purchase.order.advance.payment"