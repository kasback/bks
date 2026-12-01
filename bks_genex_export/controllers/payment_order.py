from odoo import _, http
from odoo.exceptions import UserError
from odoo.http import content_disposition, request


class BksPaymentOrderController(http.Controller):
    @http.route(
        "/bks/payment_order/<int:payment_id>/<string:kind>",
        type="http",
        auth="user",
    )
    def download_payment_order(self, payment_id, kind, **kwargs):
        if kind not in ("local", "foreign"):
            return request.not_found()
        payment = request.env["account.payment"].browse(payment_id)
        if not payment.exists():
            return request.not_found()
        try:
            payment.check_access("read")
            payment._bks_check_payment_order_print_eligibility()
            if kind == "foreign":
                if not payment._bks_is_foreign_transfer():
                    raise UserError(
                        _(
                            "L'ordre de paiement à l'étranger est réservé au mode "
                            "Virement à l'étranger."
                        )
                    )
                raw, filename, mimetype = payment._bks_render_foreign_payment_order_file()
            else:
                if payment._bks_is_foreign_transfer():
                    raise UserError(
                        _("Ce paiement utilise l'ordre de paiement à l'étranger.")
                    )
                raw, filename, mimetype = payment._bks_render_payment_order_file()
        except UserError as error:
            return request.make_response(str(error), status=403)
        return request.make_response(
            raw,
            headers=[
                ("Content-Type", mimetype),
                ("Content-Disposition", content_disposition(filename)),
            ],
        )
