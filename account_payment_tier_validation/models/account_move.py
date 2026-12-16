# Copyright 2025 Spearhead - Ricardo Jara
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import _, api, fields, models
from odoo.exceptions import UserError


_BKS_FOREIGN_TRANSFER_DGI_CODE = "8"
_BKS_MA_TRANSFER_DGI_CODE = "4"
_BKS_INVOICE_PAY_GROUP = "account_payment_tier_validation.group_bks_invoice_pay"


class AccountMove(models.Model):
    _inherit = "account.move"

    l10n_ma_reports_payment_method = fields.Selection(
        selection_add=[(_BKS_FOREIGN_TRANSFER_DGI_CODE, "Virement à l'étranger")],
        ondelete={_BKS_FOREIGN_TRANSFER_DGI_CODE: "set null"},
    )

    bks_draft_payment_name = fields.Char(
        string="Numéro de paiement",
        compute="_compute_bks_draft_payment_name",
    )
    bks_show_invoice_pay_button = fields.Boolean(
        compute="_compute_bks_show_invoice_pay_button",
    )

    @api.model
    def _bks_user_has_explicit_invoice_pay_group(self):
        """Pas les groupes impliqués (ex. via Chargé / Responsable de règlement)."""
        if self.env.su:
            return True
        group = self.env.ref(_BKS_INVOICE_PAY_GROUP, raise_if_not_found=False)
        return bool(group and group.id in self.env.user.group_ids.ids)

    @api.depends_context("uid")
    def _compute_bks_show_invoice_pay_button(self):
        show = self._bks_user_has_explicit_invoice_pay_group()
        for move in self:
            move.bks_show_invoice_pay_button = show

    @api.depends("state", "name", "origin_payment_id.name")
    def _compute_bks_draft_payment_name(self):
        """Numéro de paiement tant que la pièce n'a pas son numéro de journal."""
        for move in self:
            payment_name = move.sudo().origin_payment_id.name
            if (
                move.state != "posted"
                and payment_name
                and payment_name != "/"
                and (not move.name or move.name == "/")
            ):
                move.bks_draft_payment_name = payment_name
            else:
                move.bks_draft_payment_name = False

    @api.depends("origin_payment_id")
    def _compute_l10n_ma_reports_payment_method(self):
        super()._compute_l10n_ma_reports_payment_method()
        # Le code 8 est interne. La facture et la liasse fiscale restent en virement (4).
        for move in self:
            if move.l10n_ma_reports_payment_method == _BKS_FOREIGN_TRANSFER_DGI_CODE:
                move.l10n_ma_reports_payment_method = _BKS_MA_TRANSFER_DGI_CODE

    def _bks_blocking_matched_payments(self):
        self.ensure_one()
        return self.matched_payment_ids.filtered(
            lambda pay: pay.state in ("draft", "in_process", "paid")
        )

    def _bks_raise_if_payments_block(self, action_label):
        for move in self:
            if not move.is_invoice(include_receipts=True):
                continue
            payments = move._bks_blocking_matched_payments()
            if payments:
                names = ", ".join(payments[:10].mapped("display_name"))
                raise UserError(
                    _(
                        "Impossible de %(action)s cette facture : un paiement "
                        "est lié (brouillon, en cours ou validé) (%(payments)s).",
                        action=action_label,
                        payments=names,
                    )
                )

    def button_draft(self):
        self._bks_raise_if_payments_block(_("remettre en brouillon"))
        return super().button_draft()

    def button_cancel(self):
        self._bks_raise_if_payments_block(_("annuler"))
        return super().button_cancel()

    def action_reverse(self):
        self._bks_raise_if_payments_block(_("extourner"))
        return super().action_reverse()

    def _bks_settlement_payments(self):
        """Paiements de la facture, hors annulés et hors retenue de garantie."""
        self.ensure_one()
        payments = (self.matched_payment_ids | self.reconciled_payment_ids).exists()
        payments = payments.filtered(lambda pay: pay.state != "canceled")
        if "bks_guarantee_move_id" in payments._fields:
            payments = payments.filtered(lambda pay: not pay.bks_guarantee_move_id)
        return payments

    def _bks_raise_if_open_payment(self):
        """Une facture n'accepte qu'un paiement tant qu'il n'est pas annulé."""
        details = []
        for move in self.filtered(lambda move: move.is_invoice(include_receipts=True)):
            payments = move._bks_settlement_payments()
            if not payments:
                continue
            names = ", ".join(payments[:5].mapped("display_name"))
            details.append(
                _("%(invoice)s : %(payments)s", invoice=move.display_name, payments=names)
            )
        if details:
            raise UserError(
                _(
                    "Un paiement non annulé existe déjà pour : %(details)s. "
                    "Une facture ne peut avoir qu'un seul paiement. "
                    "Annulez le paiement existant pour en créer un autre.",
                    details=" ; ".join(details),
                )
            )

    def _bks_payments_linked_to_accounting_moves(self):
        payments = self.env["account.payment"]
        for move in self:
            if move.origin_payment_id:
                payments |= move.origin_payment_id
            payments |= move.payment_ids
        return payments

    def _reverse_moves(self, default_values_list=None, cancel=False):
        payments = self._bks_payments_linked_to_accounting_moves()
        reverse_moves = super()._reverse_moves(
            default_values_list=default_values_list, cancel=cancel
        )
        if cancel:
            payments._bks_cancel_after_account_move_reversal()
        return reverse_moves

    def write(self, vals):
        res = super().write(vals)
        if vals.get("state") == "cancel":
            self.filtered(
                lambda move: move.state == "cancel"
            )._bks_payments_linked_to_accounting_moves()._bks_cancel_after_account_move_reversal()
        if "matched_payment_ids" in vals:
            duplicates = self.filtered(
                lambda move: move.is_invoice(include_receipts=True)
                and len(move._bks_settlement_payments()) > 1
            )
            duplicates._bks_raise_if_open_payment()
        return res

    def _bks_check_can_register_payment(self):
        if self._bks_user_has_explicit_invoice_pay_group():
            return
        raise UserError(
            _(
                "Vous n'avez pas le droit d'enregistrer un paiement sur une "
                "facture (groupe « Payer / enregistrer un paiement sur facture »)."
            )
        )

    def action_register_payment(self):
        self._bks_check_can_register_payment()
        return super().action_register_payment()

    def action_force_register_payment(self):
        self._bks_check_can_register_payment()
        return super().action_force_register_payment()

    def js_assign_outstanding_line(self, line_id):
        if self.is_invoice(include_receipts=True):
            self._bks_check_can_register_payment()
        return super().js_assign_outstanding_line(line_id)

    def js_remove_outstanding_partial(self, partial_id):
        if self.is_invoice(include_receipts=True):
            self._bks_check_can_register_payment()
        return super().js_remove_outstanding_partial(partial_id)


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    bks_show_invoice_pay_button = fields.Boolean(
        related="move_id.bks_show_invoice_pay_button",
    )

    def action_register_payment(self, ctx=None):
        self.mapped("move_id")._bks_check_can_register_payment()
        self.mapped("move_id")._bks_raise_if_open_payment()
        return super().action_register_payment(ctx=ctx)

    def action_payment_items_register_payment(self):
        self.mapped("move_id")._bks_check_can_register_payment()
        return super().action_payment_items_register_payment()
