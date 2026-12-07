from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class AccountPayment(models.Model):
    _inherit = "account.payment"

    genex_exported = fields.Boolean(
        string="Exporté GENEX",
        copy=False,
        readonly=True,
        index=True,
        help="Paiement transmis à iMal via l'export GENEX (indépendant de l'écriture).",
    )
    genex_export_date = fields.Datetime(
        string="Date export GENEX",
        copy=False,
        readonly=True,
    )
    genex_export_user_id = fields.Many2one(
        comodel_name="res.users",
        string="Export GENEX par",
        copy=False,
        readonly=True,
    )
    bks_show_genex_export_button = fields.Boolean(
        compute="_compute_bks_genex_payment_buttons",
    )
    bks_payment_order_printed = fields.Boolean(
        string="Ordre de paiement imprimé",
        copy=False,
        readonly=True,
        help="Première impression de l'ordre de paiement. "
        "Débloque Valider pour les chèques et les virements à l'étranger.",
    )

    def _bks_filter_genex_export_payments(self):
        """Paiements éligibles à l'export iMal (virements bancaires uniquement)."""
        if hasattr(self, "_bks_is_ma_bank_transfer"):
            return self.filtered(lambda pay: pay._bks_is_ma_bank_transfer())
        return self

    @api.depends(
        "state",
        "validation_status",
        "move_id",
        "genex_exported",
        "bks_tier_governed",
        "payment_method_line_id",
        "l10n_ma_reports_payment_method",
    )
    def _compute_bks_genex_payment_buttons(self):
        for pay in self:
            pay.bks_show_genex_export_button = (
                pay.bks_tier_governed
                and pay.validation_status == "validated"
                and pay.state == "in_process"
                and pay.move_id
                and not pay.genex_exported
                and pay._bks_is_ma_bank_transfer()
            )

    def _bks_validate_unlocked(self):
        """Virement : export GENEX. Chèque et virement étranger : ordre imprimé."""
        self.ensure_one()
        if self._bks_is_check() or self._bks_is_foreign_transfer():
            return bool(self.bks_payment_order_printed)
        return bool(self.genex_exported)

    @api.depends(
        "state",
        "genex_exported",
        "bks_payment_order_printed",
        "validation_status",
        "amount",
        "payment_type",
        "partner_type",
        "company_id",
        "bks_tier_governed",
        "payment_method_line_id",
        "l10n_ma_reports_payment_method",
    )
    def _compute_bks_payment_buttons(self):
        super()._compute_bks_payment_buttons()
        for pay in self.filtered("bks_tier_governed"):
            pay.bks_show_validate_button = (
                pay.validation_status == "validated"
                and pay.state == "in_process"
                and pay._bks_validate_unlocked()
            )
            pay.bks_show_reset_to_draft_button = (
                pay.state not in ("draft", "canceled")
                and not pay._bks_validate_unlocked()
            )

    @api.model
    def _get_validation_exceptions(self, extra_domain=None, add_base_exceptions=True):
        res = super()._get_validation_exceptions(extra_domain, add_base_exceptions)
        return res + [
            "genex_exported",
            "genex_export_date",
            "genex_export_user_id",
            "bks_payment_order_printed",
        ]

    def _mark_genex_exported(self):
        self.write(
            {
                "genex_exported": True,
                "genex_export_date": fields.Datetime.now(),
                "genex_export_user_id": self.env.user.id,
            }
        )

    def _bks_check_genex_export_eligibility(self):
        errors = []
        for pay in self:
            if not pay.bks_tier_governed:
                errors.append(
                    _("%(name)s : hors circuit de règlement.", name=pay.display_name)
                )
                continue
            if pay.validation_status != "validated":
                errors.append(
                    _(
                        "%(name)s : le circuit de validation n'est pas approuvé.",
                        name=pay.display_name,
                    )
                )
            if pay.state != "in_process":
                errors.append(
                    _(
                        "%(name)s : le paiement doit être en cours de traitement.",
                        name=pay.display_name,
                    )
                )
            if not pay.move_id:
                errors.append(
                    _(
                        "%(name)s : aucune écriture comptable associée.",
                        name=pay.display_name,
                    )
                )
            elif pay.genex_exported:
                errors.append(
                    _(
                        "%(name)s : déjà exporté GENEX.",
                        name=pay.display_name,
                    )
                )
            elif not pay._bks_is_ma_bank_transfer():
                errors.append(
                    _(
                        "%(name)s : seuls les virements bancaires sont exportables "
                        "vers iMal.",
                        name=pay.display_name,
                    )
                )
        if errors:
            raise UserError("\n".join(errors))

    def action_open_genex_export_wizard(self):
        payments = self._bks_filter_genex_export_payments()
        if not payments:
            raise UserError(
                _(
                    "Aucun paiement en mode virement bancaire sélectionné "
                    "pour l'export iMal."
                )
            )
        payments._bks_check_genex_export_eligibility()
        dates = payments.mapped("date")
        wizard = self.env["bks.genex.export.wizard"].create(
            {
                "date_from": min(dates),
                "date_to": max(dates),
                "payment_ids": [(6, 0, payments.ids)],
                "bks_payment_export": True,
            }
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Exporter paiement"),
            "res_model": "bks.genex.export.wizard",
            "view_mode": "form",
            "res_id": wizard.id,
            "target": "new",
        }

    def action_validate(self):
        governed = self._bks_requires_tier_before_validate()
        blocked = governed.filtered(lambda pay: not pay._bks_validate_unlocked())
        if blocked:
            messages = []
            if blocked.filtered(
                lambda pay: pay._bks_is_check() or pay._bks_is_foreign_transfer()
            ):
                messages.append(
                    _(
                        "Imprimez d'abord l'ordre de paiement avant de "
                        "comptabiliser définitivement le chèque ou le "
                        "virement à l'étranger."
                    )
                )
            if blocked.filtered(
                lambda pay: not (
                    pay._bks_is_check() or pay._bks_is_foreign_transfer()
                )
            ):
                messages.append(
                    _(
                        "Exportez d'abord le paiement vers GENEX avant de le "
                        "comptabiliser définitivement."
                    )
                )
            raise ValidationError("\n".join(messages))
        return super().action_validate()

    def action_draft(self):
        locked = self.filtered(lambda pay: pay._bks_validate_unlocked())
        if locked:
            messages = []
            if locked.filtered(
                lambda pay: pay._bks_is_check() or pay._bks_is_foreign_transfer()
            ):
                messages.append(
                    _(
                        "Impossible de remettre en brouillon un chèque ou un "
                        "virement à l'étranger dont l'ordre de paiement a "
                        "déjà été imprimé."
                    )
                )
            if locked.filtered(
                lambda pay: not (
                    pay._bks_is_check() or pay._bks_is_foreign_transfer()
                )
            ):
                messages.append(
                    _(
                        "Impossible de remettre en brouillon un paiement "
                        "déjà exporté GENEX."
                    )
                )
            raise UserError("\n".join(messages))
        return super().action_draft()

    def restart_validation(self):
        exported = self.filtered("genex_exported")
        if exported:
            raise UserError(
                _(
                    "Impossible de recommencer la validation d'un paiement "
                    "déjà exporté GENEX."
                )
            )
        return super().restart_validation()
