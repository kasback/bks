# Copyright <2020> PESOL <info@pesol.es>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl)

from odoo import _, api, fields, models
from odoo.api import NewId
from odoo.exceptions import UserError, ValidationError


class AccountMove(models.Model):
    _name = "account.move"
    _inherit = ["account.move", "tier.validation"]
    _state_from = ["draft"]
    _state_to = ["posted"]

    _tier_validation_manual_config = False

    bks_show_cancel_button = fields.Boolean(compute="_compute_bks_show_cancel_button")
    bks_can_request_invoice_validation = fields.Boolean(
        compute="_compute_bks_can_request_invoice_validation",
    )

    @api.depends_context("uid")
    def _compute_bks_can_request_invoice_validation(self):
        can = self.env.user.has_group(
            "account_move_tier_validation.group_bks_invoice_request_validation"
        )
        for move in self:
            move.bks_can_request_invoice_validation = can

    @api.depends("state", "validation_status", "company_id", "review_ids.status")
    def _compute_bks_show_cancel_button(self):
        """Annuler seulement avant soumission, ou après un rejet."""
        for move in self:
            if not move.id or move.state != "draft":
                move.bks_show_cancel_button = False
                continue
            if not move._bks_tier_definitions_apply():
                move.bks_show_cancel_button = True
                continue
            move.bks_show_cancel_button = move.validation_status in ("no", "rejected")

    def _bks_user_can_cancel_invoice(self):
        return self.env.su or self.env.user.has_group(
            "account_move_tier_validation.group_bks_invoice_cancel"
        )

    def _bks_user_can_request_invoice_validation(self):
        return self.env.su or self.env.user.has_group(
            "account_move_tier_validation.group_bks_invoice_request_validation"
        )

    def _bks_user_can_duplicate_invoice(self):
        return self.env.su or self.env.user.has_group(
            "account_move_tier_validation.group_bks_invoice_duplicate"
        )

    def request_validation(self):
        moves = self.filtered(
            lambda move: move.is_invoice(include_receipts=True)
        )
        if moves and not self._bks_user_can_request_invoice_validation():
            raise UserError(
                _("Vous n'avez pas le droit de demander la validation d'une facture.")
            )
        return super().request_validation()

    @api.model
    def _bks_user_can_duplicate(self):
        return self._bks_user_can_duplicate_invoice()

    def copy(self, default=None):
        invoices = self.filtered(lambda move: move.is_invoice(include_receipts=True))
        if invoices and not self._bks_user_can_duplicate_invoice():
            raise UserError(_("Vous n'avez pas le droit de dupliquer une facture."))
        return super().copy(default=default)

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type="form", **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        return key + (self._bks_user_can_duplicate(),)

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type in ("form", "list") and not self._bks_user_can_duplicate():
            arch.set("duplicate", "0")
        return arch, view

    def button_cancel(self):
        invoices = self.filtered(lambda move: move.is_invoice(include_receipts=True))
        if invoices and not self._bks_user_can_cancel_invoice():
            raise UserError(_("Vous n'avez pas le droit d'annuler une facture."))
        blocked = self.filtered(
            lambda move: move._bks_tier_definitions_apply()
            and move.validation_status not in ("no", "rejected")
        )
        if blocked:
            in_circuit = blocked.filtered(
                lambda move: move.validation_status != "validated"
            )
            messages = []
            if in_circuit:
                messages.append(
                    _(
                        "Impossible d'annuler une facture pendant le circuit "
                        "de validation."
                    )
                )
            if blocked - in_circuit:
                messages.append(
                    _(
                        "Impossible d'annuler une facture déjà approuvée "
                        "dans le circuit de validation."
                    )
                )
            raise UserError("\n".join(messages))
        return super().button_cancel()

    def _bks_tier_definitions_apply(self):
        self.ensure_one()
        tiers = self.env["tier.definition"].search(
            [
                ("model", "=", self._name),
                ("company_id", "in", [False] + self._get_company().ids),
            ]
        )
        return any(self.evaluate_tier(tier) for tier in tiers)

    @api.depends("need_validation", "state", "company_id")
    def _compute_hide_post_button(self):
        result = super()._compute_hide_post_button()
        for move in self:
            if move.state != "draft":
                continue
            if move.need_validation:
                move.hide_post_button = True
            elif isinstance(move.id, NewId) and move._bks_tier_definitions_apply():
                move.hide_post_button = True
        return result

    def _get_under_validation_exceptions(self):
        return super()._get_under_validation_exceptions() + ["needed_terms_dirty"]

    def _get_validation_exceptions(self, extra_domain=None, add_base_exceptions=True):
        res = super()._get_validation_exceptions(extra_domain, add_base_exceptions)
        am_exceptions = [
            "amount_total",
            "needed_terms_dirty",
            "is_manually_modified",
            "is_move_sent",
            "sending_data",
            "matched_payment_ids",
            "payment_state",
        ]
        return res + am_exceptions

    def _get_to_validate_message_name(self):
        if self.move_type == "in_invoice":
            return self.env._("Bill")
        if self.move_type == "in_refund":
            return self.env._("Refund")
        if self.move_type == "out_invoice":
            return self.env._("Invoice")
        if self.move_type == "out_refund":
            return self.env._("Credit Note")
        if self.move_type == "entry":
            return self.env._("Journal Entry")
        return super()._get_to_validate_message_name()

    def action_post(self):
        if self.env.context.get("bks_skip_move_tier"):
            return super().action_post()
        for move in self:
            if not move._bks_tier_definitions_apply():
                continue
            if isinstance(move.id, NewId):
                raise ValidationError(
                    self.env._(
                        "Enregistrez la facture avant de la comptabiliser."
                    )
                )
            if not move.review_ids:
                move.request_validation()
            if move.validation_status != "validated":
                raise ValidationError(
                    self.env._(
                        "Cette pièce doit être approuvée dans le circuit de "
                        "validation avant d'être comptabilisée."
                    )
                )
        return super().action_post()
