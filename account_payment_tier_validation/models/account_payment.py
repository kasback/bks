# Copyright 2025 Spearhead - Ricardo Jara
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import Command, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class AccountPayment(models.Model):
    _name = "account.payment"
    _inherit = ["account.payment", "tier.validation"]
    _state_from = ["draft", "in_process"]
    _state_to = ["paid"]
    _cancel_state = "canceled"

    _tier_validation_manual_config = False

    @api.model
    def load(self, fields, data):
        if not self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_import"
        ):
            raise AccessError(_("Vous n'avez pas le droit d'importer des paiements."))
        return super().load(fields, data)

    bks_tier_governed = fields.Boolean(compute="_compute_bks_payment_buttons")
    bks_show_confirm_button = fields.Boolean(compute="_compute_bks_payment_buttons")
    bks_show_validate_button = fields.Boolean(compute="_compute_bks_payment_buttons")
    bks_show_reset_to_draft_button = fields.Boolean(
        compute="_compute_bks_payment_buttons"
    )
    bks_show_cancel_button = fields.Boolean(compute="_compute_bks_payment_buttons")
    bks_can_edit_payment_amount = fields.Boolean(
        compute="_compute_bks_can_edit_payment_amount",
    )
    bks_can_edit_payment_date = fields.Boolean(
        compute="_compute_bks_can_edit_payment_date",
    )
    @api.model
    def _get_validation_exceptions(self, extra_domain=None, add_base_exceptions=True):
        res = super()._get_validation_exceptions(extra_domain, add_base_exceptions)
        return res + [
            "bks_register_reconcile_line_ids",
            "bks_register_forced_rate",
            "bks_marked_paid",
            "bks_conversion_difference",
            "bks_conversion_account_id",
            "bks_pay_reference",
            "date",
            "memo",
        ]

    bks_register_reconcile_line_ids = fields.Many2many(
        comodel_name="account.move.line",
        relation="account_payment_bks_register_reconcile_line_rel",
        column1="payment_id",
        column2="line_id",
        string="Lignes à lettrer (wizard)",
        copy=False,
        help="Lignes facture en attente de lettrage après approbation du paiement.",
    )
    bks_register_forced_rate = fields.Float(
        string="Taux wizard",
        copy=False,
        help="Taux forcé lors de l'enregistrement du paiement (écart de change).",
    )
    bks_conversion_move_id = fields.Many2one(
        comodel_name="account.move",
        string="Écart de conversion",
        copy=False,
        readonly=True,
        help="Écart entre le montant décaissé (cours de règlement) et le montant "
        "comptabilisé sur la facture (cours de comptabilisation), constaté sur "
        "le compte pivot du mode de règlement.",
    )
    bks_conversion_difference = fields.Monetary(
        string="Écart de conversion à constater",
        currency_field="company_currency_id",
        copy=False,
        help="Écart calculé à la comptabilisation du paiement, constaté "
        "seulement au passage en Payé.",
    )
    bks_conversion_account_id = fields.Many2one(
        comodel_name="account.account",
        string="Compte pivot de l'écart",
        copy=False,
    )
    bks_marked_paid = fields.Boolean(
        string="Validé Payé",
        copy=False,
        help="Le bouton Valider a été confirmé. Empêche le recalcul d'état "
        "de repasser le paiement en cours une fois l'écriture comptabilisée.",
    )
    bks_pay_reference = fields.Char(
        string="Numéro PAY",
        copy=False,
        readonly=True,
        index=True,
        help="Numéro de séquence PAY (export GENEX / VDM). Conservé lorsque "
        "le nom du paiement devient celui de l'écriture bancaire après validation.",
    )

    @api.depends(
        "state",
        "move_id",
        "validation_status",
        "amount",
        "payment_type",
        "partner_type",
        "company_id",
    )
    def _compute_bks_payment_buttons(self):
        for pay in self:
            governed = pay._bks_tier_definition_applies()
            pay.bks_tier_governed = governed
            if governed:
                pay.bks_show_confirm_button = (
                    pay.state == "draft"
                    and pay.validation_status == "validated"
                )
                pay.bks_show_validate_button = (
                    pay.validation_status == "validated"
                    and pay.state == "in_process"
                )
                pay.bks_show_reset_to_draft_button = pay.state not in (
                    "draft",
                    "canceled",
                )
                pay.bks_show_cancel_button = pay.state in ("draft", "in_process")
            else:
                pay.bks_show_confirm_button = pay.state == "draft"
                pay.bks_show_validate_button = (
                    pay.state == "in_process" and not pay.move_id
                )
                pay.bks_show_reset_to_draft_button = pay.state not in ("draft",)
                pay.bks_show_cancel_button = pay.state == "draft" or (
                    pay.state == "in_process" and pay.is_sent
                )

    @api.depends_context("uid")
    @api.depends("state", "move_id.state")
    def _compute_bks_can_edit_payment_amount(self):
        can = self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_amount"
        )
        for pay in self:
            pay.bks_can_edit_payment_amount = can and not pay._bks_amount_is_locked()

    @api.depends_context("uid")
    @api.depends("state", "move_id.state")
    def _compute_bks_can_edit_payment_date(self):
        can = self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_date"
        )
        for pay in self:
            pay.bks_can_edit_payment_date = can and not pay._bks_date_is_locked()

    def _bks_amount_is_locked(self):
        self.ensure_one()
        if self.state in ("paid", "canceled", "rejected"):
            return True
        return bool(self.move_id) and self.move_id.state == "posted"

    def _bks_check_amount_edit(self, vals):
        if "amount" not in vals or self.env.su:
            return
        new_amount = vals["amount"]
        changing = self.filtered(
            lambda pay: not pay.currency_id.is_zero(pay.amount - new_amount)
        )
        if not changing:
            return
        if not self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_amount"
        ):
            raise UserError(
                _("Vous n'avez pas le droit de modifier le montant du paiement.")
            )
        locked = changing.filtered(lambda pay: pay._bks_amount_is_locked())
        if locked:
            raise UserError(
                _(
                    "Le montant ne peut plus être modifié sur un paiement "
                    "payé, annulé, rejeté ou déjà comptabilisé."
                )
            )

    def _bks_date_is_locked(self):
        """Figée au Payé, pas à la comptabilisation du passage en cours."""
        self.ensure_one()
        return self.state in ("paid", "canceled", "rejected")

    def _bks_check_memo_edit(self, vals):
        if "memo" not in vals or self.env.su:
            return
        new_memo = vals.get("memo") or ""
        changing = self.filtered(lambda pay: (pay.memo or "") != new_memo)
        if changing:
            raise UserError(_("Le mémo du paiement n'est pas modifiable."))

    def _bks_check_date_edit(self, vals):
        if "date" not in vals or self.env.su:
            return
        new_date = fields.Date.to_date(vals["date"])
        changing = self.filtered(lambda pay: pay.date != new_date)
        if not changing:
            return
        if not self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_date"
        ):
            raise UserError(
                _("Vous n'avez pas le droit de modifier la date du paiement.")
            )
        locked = changing.filtered(lambda pay: pay._bks_date_is_locked())
        if locked:
            raise UserError(
                _(
                    "La date de paiement n'est plus modifiable une fois le "
                    "paiement payé, annulé ou rejeté."
                )
            )

    def _check_allow_write_under_validation(self, vals):
        extra = set()
        if "date" in vals and self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_date"
        ):
            extra.add("date")
        if "amount" in vals and self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_amount"
        ):
            extra.add("amount")
        if extra:
            other = {key: value for key, value in vals.items() if key not in extra}
            if not other:
                return True
            return super()._check_allow_write_under_validation(other)
        return super()._check_allow_write_under_validation(vals)

    def write(self, vals):
        self._bks_check_amount_edit(vals)
        self._bks_check_date_edit(vals)
        self._bks_check_memo_edit(vals)
        res = super().write(vals)
        if "date" in vals:
            self._bks_sync_posted_move_date()
        return res

    def _bks_sync_posted_move_date(self):
        """La synchro standard ignore une écriture déjà comptabilisée."""
        for pay in self.filtered(
            lambda payment: payment.move_id
            and payment.move_id.state == "posted"
            and payment.move_id.date != payment.date
        ):
            pay.move_id.with_context(
                skip_readonly_check=True,
                skip_validation_check=True,
                bks_skip_move_tier=True,
            ).write({"date": pay.date})

    @api.depends(
        "reconciled_invoice_ids.payment_state",
        "reconciled_bill_ids.payment_state",
        "move_id.line_ids.amount_residual",
        "move_id.state",
        "bks_marked_paid",
    )
    def _compute_state(self):
        """Rester « En cours » après comptabilisation, jusqu'au bouton Valider.

        Odoo standard passe en payé dès que le compte de liquidité n'est pas
        lettrable (cas du compte pivot 369908). L'écriture est comptabilisée
        dès le passage en cours : sans ce garde-fou, le paiement basculerait
        en Payé avant la validation finale.
        """
        super()._compute_state()
        for pay in self:
            if (
                pay.state == "paid"
                and not pay.bks_marked_paid
                and pay._bks_tier_definition_applies()
            ):
                pay.state = "in_process"

    @api.model
    def _bks_user_can_duplicate(self):
        return self.env.su or self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_duplicate"
        )

    def copy(self, default=None):
        if not self._bks_user_can_duplicate():
            raise UserError(
                _("Vous n'avez pas le droit de dupliquer un paiement.")
            )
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

    def _synchronize_to_moves(self, changed_fields):
        # L'écriture reste en brouillon en cours de traitement : la date
        # (et le montant) doivent se reporter sans bloquer le circuit pièce.
        return super(
            AccountPayment,
            self.with_context(skip_validation_check=True),
        )._synchronize_to_moves(changed_fields)

    def _check_tier_state_transition(self, vals):
        if vals.get(self._state_field) != "paid":
            return False
        return super()._check_tier_state_transition(vals)

    def _bks_tier_definition_applies(self):
        self.ensure_one()
        tiers = (
            self.env["tier.definition"]
            .with_context(active_test=True)
            .search(
                [
                    ("model", "=", self._name),
                    ("company_id", "in", [False] + self._get_company().ids),
                ]
            )
        )
        return any(self.evaluate_tier(tier) for tier in tiers)

    def _bks_keep_payment_move_in_draft(self):
        """Brouillon tant que le paiement n'est pas passé en cours de traitement."""
        self.ensure_one()
        return (
            self._bks_tier_definition_applies()
            and self.state not in ("in_process", "paid", "canceled", "rejected")
        )

    def _bks_requires_tier_before_validate(self):
        return self.filtered(lambda pay: pay._bks_tier_definition_applies())

    @staticmethod
    def _bks_is_invalid_payment_name(name):
        return not name or name in ("/",)

    def _bks_sequence_payment_name(self):
        self.ensure_one()
        return (
            self.env["ir.sequence"]
            .with_company(self.company_id)
            .next_by_code("account.payment", sequence_date=self.date)
        )

    def _bks_resolve_tier_payment_name(self):
        self.ensure_one()
        move = self.move_id
        if move and move.state == "posted":
            move_name = move.name
            if not self._bks_is_invalid_payment_name(move_name):
                return move_name
        origin_name = self._origin.name if self.id else False
        if not self._bks_is_invalid_payment_name(origin_name):
            return origin_name
        return self._bks_sequence_payment_name()

    @api.depends("move_id.name", "move_id.state", "state", "date", "company_id")
    def _compute_name(self):
        tier = self.filtered(lambda p: p._bks_tier_definition_applies())
        super(AccountPayment, self - tier)._compute_name()
        for payment in tier.filtered(lambda p: p.state in ("draft", "in_process", "paid")):
            old_name = payment.name
            new_name = payment._bks_resolve_tier_payment_name()
            if not payment.bks_pay_reference:
                pay_ref = False
                if payment._bks_is_pay_sequence_name(old_name) and old_name != new_name:
                    pay_ref = old_name
                elif payment._bks_is_pay_sequence_name(new_name):
                    pay_ref = new_name
                if pay_ref:
                    payment.with_context(skip_validation_check=True).write(
                        {"bks_pay_reference": pay_ref}
                    )
            payment.name = new_name

    @staticmethod
    def _bks_is_pay_sequence_name(name):
        return bool(name and str(name).strip().startswith("PAY"))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("memo") and not vals.get("payment_reference"):
                vals["payment_reference"] = vals["memo"]
        payments = super().create(vals_list)
        for pay in payments.filtered(
            lambda p: not p.bks_pay_reference and p._bks_is_pay_sequence_name(p.name)
        ):
            pay.with_context(skip_validation_check=True).write(
                {"bks_pay_reference": pay.name}
            )
        return payments

    def _tier_validation_check_state_on_write(self, vals):
        """Approbation tier obligatoire avant Valider (payé / comptabilisation)."""
        new_state = vals.get(self._state_field)
        if new_state != "paid":
            return super()._tier_validation_check_state_on_write(vals)
        for rec in self:
            if rec._tier_validation_get_current_state_value() not in (
                "draft",
                "in_process",
                False,
            ):
                continue
            if not rec._bks_tier_definition_applies():
                continue
            if not rec.review_ids:
                rec.request_validation()
            if rec.validation_status != "validated":
                pending = rec.review_ids.filtered(
                    lambda review: review.status == "pending"
                ).mapped("name")
                steps = "\n- ".join(pending) if pending else _("(aucune)")
                raise ValidationError(
                    _(
                        "Ce paiement doit être approuvé dans le circuit de "
                        "validation avant d'être validé.\n"
                        "Étapes en attente :\n- %(steps)s",
                        steps=steps,
                    )
                )

    def _bks_generate_draft_journal_entry(
        self, write_off_line_vals=None, force_balance=None, line_ids=None
    ):
        need_move = self.filtered(lambda p: not p.move_id and p.outstanding_account_id)
        assert len(self) == 1 or (
            not write_off_line_vals and not force_balance and not line_ids
        )
        move_vals = [
            pay._generate_move_vals(write_off_line_vals, force_balance, line_ids)
            for pay in need_move
        ]
        moves = self.env["account.move"].create(move_vals)
        for pay, move in zip(need_move, moves, strict=False):
            pay.with_context(skip_validation_check=True).write({"move_id": move.id})

    def _generate_journal_entry(self, write_off_line_vals=None, force_balance=None, line_ids=None):
        draft_only_ctx = self.env.context.get("bks_payment_draft_only")
        draft_payments = self.filtered(
            lambda p: draft_only_ctx or p._bks_keep_payment_move_in_draft()
        )
        to_confirm = self - draft_payments
        if to_confirm:
            super(AccountPayment, to_confirm)._generate_journal_entry(
                write_off_line_vals=write_off_line_vals,
                force_balance=force_balance,
                line_ids=line_ids,
            )
        if draft_payments:
            draft_payments._bks_generate_draft_journal_entry(
                write_off_line_vals=write_off_line_vals,
                force_balance=force_balance,
                line_ids=line_ids,
            )

    def _bks_ensure_outstanding_account(self):
        for pay in self:
            if pay.outstanding_account_id:
                continue
            pay.outstanding_account_id = pay._get_outstanding_account(
                pay.payment_type
            ).id

    def _bks_prepare_draft_accounting(self):
        for pay in self:
            pay._bks_ensure_outstanding_account()
            if not pay.move_id:
                pay.with_context(bks_payment_draft_only=True)._generate_journal_entry()
            elif pay.move_id.state != "draft":
                if getattr(pay, "genex_exported", False):
                    continue
                pay.move_id.button_draft()

    def _bks_post_payment_move(self):
        """Comptabilise l'écriture du paiement. L'écart de change reste pour Valider."""
        for pay in self:
            pay._bks_ensure_outstanding_account()
            if not pay.move_id:
                pay.with_context(bks_payment_draft_only=True)._generate_journal_entry()
            move = pay.move_id
            if not move or move.state != "draft":
                continue
            difference, pivot_account = pay._bks_align_payment_to_invoice_rate()
            move.with_context(
                skip_validation_check=True,
                bks_skip_move_tier=True,
            ).action_post()
            vals = {
                "bks_conversion_difference": difference or 0.0,
                "bks_conversion_account_id": pivot_account.id if difference else False,
            }
            pay.with_context(skip_validation_check=True).write(vals)

    def _bks_reconcile_register_lines(self):
        domain = [
            ("parent_state", "=", "posted"),
            ("account_type", "in", self._get_valid_payment_account_types()),
            ("reconciled", "=", False),
        ]
        for payment in self:
            lines = payment.bks_register_reconcile_line_ids
            if not lines:
                continue
            payment_lines = payment.move_id.line_ids.filtered_domain(domain)
            extra_context = {}
            if payment.bks_register_forced_rate and not payment.bks_conversion_move_id:
                extra_context["forced_rate_from_register_payment"] = (
                    payment.bks_register_forced_rate
                )
            for account in payment_lines.account_id:
                (payment_lines + lines).with_context(**extra_context).filtered_domain(
                    [
                        ("account_id", "=", account.id),
                        ("reconciled", "=", False),
                    ]
                ).reconcile()
            lines.move_id.matched_payment_ids += payment
            payment.with_context(skip_validation_check=True).write(
                {
                    "bks_register_reconcile_line_ids": [(5, 0, 0)],
                    "bks_register_forced_rate": 0.0,
                }
            )

    def action_post(self):
        """Confirmer : en cours de traitement et comptabiliser l'écriture."""
        governed = self.filtered(lambda pay: pay._bks_tier_definition_applies())
        not_approved = governed.filtered(
            lambda pay: pay.validation_status != "validated"
        )
        if not_approved:
            raise ValidationError(
                _(
                    "Confirmez le paiement uniquement après approbation "
                    "du circuit de règlement."
                )
            )
        standard = self - governed
        if standard:
            super(AccountPayment, standard).action_post()
        to_confirm = governed.filtered(lambda pay: pay.state in ("draft", False))
        if to_confirm:
            to_confirm._bks_post_payment_move()
            to_confirm._write({"state": "in_process"})
            to_confirm.modified(["state", "move_id"])
            to_confirm.flush_recordset(["name"])
        return True

    def _action_open_validate_wizard(self):
        self.ensure_one()
        wizard = self.env["bks.payment.validate.wizard"].create(
            {"payment_ids": [(6, 0, self.ids)]}
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Valider le paiement"),
            "res_model": "bks.payment.validate.wizard",
            "view_mode": "form",
            "res_id": wizard.id,
            "target": "new",
        }

    def action_validate(self):
        governed = self._bks_requires_tier_before_validate()
        if governed and not self.env.context.get("bks_skip_validate_warning"):
            if len(governed) == 1:
                return governed._action_open_validate_wizard()
        blocked = governed.filtered(lambda pay: pay.validation_status != "validated")
        if blocked:
            raise ValidationError(
                _(
                    "Validez le paiement uniquement après approbation du "
                    "circuit de règlement."
                )
            )
        governed.with_context(skip_validation_check=True).write(
            {"bks_marked_paid": True}
        )
        for pay in self:
            pay._bks_ensure_outstanding_account()
            if not pay.move_id:
                pay._generate_journal_entry()
            if pay.move_id.state == "draft":
                difference, pivot_account = pay._bks_align_payment_to_invoice_rate()
                pay.move_id.with_context(
                    skip_validation_check=True,
                    bks_skip_move_tier=True,
                ).action_post()
                if difference:
                    pay._bks_create_conversion_move(difference, pivot_account)
            elif (
                not pay.bks_conversion_move_id
                and pay.bks_conversion_account_id
                and not pay.company_currency_id.is_zero(pay.bks_conversion_difference)
            ):
                pay._bks_create_conversion_move(
                    pay.bks_conversion_difference,
                    pay.bks_conversion_account_id,
                )
        self._bks_reconcile_register_lines()
        return super().action_validate()

    def _bks_paid_invoice_currency_amount(self, counterpart, invoice_currency):
        self.ensure_one()
        if self.currency_id == invoice_currency:
            return counterpart.amount_currency
        if self.bks_register_forced_rate:
            return invoice_currency.round(
                counterpart.balance * self.bks_register_forced_rate
            )
        return self.company_currency_id._convert(
            counterpart.balance, invoice_currency, self.company_id, self.date
        )

    def _bks_align_payment_to_invoice_rate(self):
        """Règlement fournisseur d'une facture en devise : écriture au cours de la facture.

        Le montant décaissé (cours du règlement) diffère du montant comptabilisé
        sur la facture ; l'écart est constaté à part sur le compte pivot du mode
        de règlement au lieu du compte fournisseur. Retourne (écart, compte pivot).
        """
        self.ensure_one()
        no_conversion = (0.0, self.env["account.account"])
        company_currency = self.company_currency_id
        invoice_lines = self.bks_register_reconcile_line_ids.filtered(
            lambda line: not line.reconciled
        )
        invoice_currency = invoice_lines.currency_id
        if (
            self.payment_type != "outbound"
            or self.partner_type != "supplier"
            or len(invoice_currency) != 1
            or invoice_currency == company_currency
            or self.currency_id not in (invoice_currency, company_currency)
            or self.bks_conversion_move_id
        ):
            return no_conversion
        move = self.move_id
        liquidity = move.line_ids.filtered(
            lambda line: line.account_id == self.outstanding_account_id
        )
        counterpart = move.line_ids.filtered(
            lambda line: line.account_id == self.destination_account_id
        )
        if len(move.line_ids) != 2 or len(liquidity) != 1 or len(counterpart) != 1:
            return no_conversion
        residual_currency = -sum(invoice_lines.mapped("amount_residual_currency"))
        residual = -sum(invoice_lines.mapped("amount_residual"))
        paid_currency = self._bks_paid_invoice_currency_amount(
            counterpart, invoice_currency
        )
        if invoice_currency.compare_amounts(residual_currency, 0) <= 0:
            return no_conversion
        if invoice_currency.compare_amounts(paid_currency, residual_currency) > 0:
            if not self.bks_register_forced_rate:
                return no_conversion
            paid_currency = residual_currency
        booked = company_currency.round(residual * paid_currency / residual_currency)
        difference = company_currency.round(counterpart.balance - booked)
        liquidity_vals = {"balance": -booked}
        if liquidity.currency_id == company_currency:
            liquidity_vals["amount_currency"] = -booked
        move.with_context(
            skip_account_move_synchronization=True,
            skip_validation_check=True,
        ).write(
            {
                "line_ids": [
                    Command.update(
                        counterpart.id,
                        {
                            "currency_id": invoice_currency.id,
                            "amount_currency": paid_currency,
                            "balance": booked,
                        },
                    ),
                    Command.update(liquidity.id, liquidity_vals),
                ]
            }
        )
        if company_currency.is_zero(difference):
            return no_conversion
        return difference, liquidity.account_id

    def _bks_create_conversion_move(self, difference, pivot_account):
        self.ensure_one()
        company = self.company_id
        if difference > 0:
            exchange_account = company.expense_currency_exchange_account_id
        else:
            exchange_account = company.income_currency_exchange_account_id
        if not exchange_account:
            raise UserError(
                _(
                    "Renseignez les comptes de gain et de perte de change "
                    "dans les paramètres de comptabilité."
                )
            )
        label = _("Écart de conversion %s", self.name)
        move = (
            self.env["account.move"]
            .with_context(skip_validation_check=True)
            .create(
                {
                    "move_type": "entry",
                    "journal_id": self.journal_id.id,
                    "date": self.date,
                    "ref": label,
                    "line_ids": [
                        Command.create(
                            {
                                "name": label,
                                "account_id": pivot_account.id,
                                "partner_id": self.partner_id.id,
                                "balance": -difference,
                            }
                        ),
                        Command.create(
                            {
                                "name": label,
                                "account_id": exchange_account.id,
                                "partner_id": self.partner_id.id,
                                "balance": difference,
                            }
                        ),
                    ],
                }
            )
        )
        move._post(soft=False)
        self.with_context(skip_validation_check=True).write(
            {"bks_conversion_move_id": move.id}
        )
        return move

    def _bks_remove_conversion_move(self):
        for pay in self.filtered("bks_conversion_move_id"):
            move = pay.bks_conversion_move_id.sudo()
            pay.with_context(skip_validation_check=True).write(
                {"bks_conversion_move_id": False}
            )
            if move.state == "posted":
                move.button_draft()
            move.unlink()

    def _bks_unlink_journal_entry(self):
        """Supprime la pièce du paiement sans le droit de suppression utilisateur.

        L'action Supprimer a été retirée des paiements. L'annulation retire
        donc l'écriture correspondante en sudo, brouillon ou déjà comptabilisée.
        """
        moves = self.move_id
        if not moves:
            return
        self.with_context(skip_validation_check=True).write(
            {
                "move_id": False,
                "bks_marked_paid": False,
                "bks_conversion_difference": 0.0,
                "bks_conversion_account_id": False,
            }
        )
        moves = moves.sudo().exists()
        to_draft = moves.filtered(lambda move: move.state != "draft")
        if to_draft:
            to_draft.button_draft()
        moves.exists().unlink()

    def action_draft(self):
        if not self._bks_user_can_draft_payment():
            raise UserError(
                _("Vous n'avez pas le droit de remettre un paiement en brouillon.")
            )
        canceled = self.filtered(lambda pay: pay.state == "canceled")
        if canceled:
            raise UserError(
                _(
                    "Un paiement annulé ne peut pas être réinitialisé. "
                    "Créez un nouveau paiement."
                )
            )
        self._bks_remove_conversion_move()
        self.with_context(skip_validation_check=True).write(
            {
                "bks_marked_paid": False,
                "bks_conversion_difference": 0.0,
                "bks_conversion_account_id": False,
            }
        )
        for pay in self:
            moves_to_reset = pay.move_id.filtered(
                lambda move: move.state in ("posted", "cancel")
            )
            pay.state = "draft"
            if moves_to_reset:
                moves_to_reset.button_draft()
        return True

    def _action_open_cancel_wizard(self):
        self.ensure_one()
        wizard = self.env["bks.payment.cancel.wizard"].create(
            {"payment_ids": [(6, 0, self.ids)]}
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Annuler le paiement"),
            "res_model": "bks.payment.cancel.wizard",
            "view_mode": "form",
            "res_id": wizard.id,
            "target": "new",
        }

    def _bks_cancel_after_account_move_reversal(self):
        """Annule le paiement quand son écriture comptable est extournée / annulée."""
        payments = self.filtered(lambda pay: pay.state != "canceled")
        if not payments:
            return
        payments._bks_remove_conversion_move()
        payments.with_context(skip_validation_check=True).write(
            {
                "bks_marked_paid": False,
                "bks_conversion_difference": 0.0,
                "bks_conversion_account_id": False,
                "state": "canceled",
            }
        )

    def _bks_user_can_cancel_payment(self):
        return self.env.su or self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_cancel"
        )

    def _bks_user_can_draft_payment(self):
        return self.env.su or self.env.user.has_group(
            "account_payment_tier_validation.group_bks_payment_draft"
        )

    def action_cancel(self):
        if not self._bks_user_can_cancel_payment():
            raise UserError(_("Vous n'avez pas le droit d'annuler un paiement."))
        governed = self.filtered(lambda pay: pay._bks_tier_definition_applies())
        in_circuit = governed.filtered(
            lambda pay: pay.validation_status not in ("no", "rejected", "validated")
        )
        if in_circuit:
            raise UserError(
                _(
                    "Impossible d'annuler un paiement pendant le circuit "
                    "de validation."
                )
            )
        if governed and not self.env.context.get("bks_skip_cancel_warning"):
            if len(governed) == 1:
                return governed._action_open_cancel_wizard()
        self._bks_remove_conversion_move()
        self._bks_unlink_journal_entry()
        return super().action_cancel()

    def _get_to_validate_message_name(self):
        if self.payment_type == "outbound":
            return self.env._("Vendor Payment")
        if self.payment_type == "inbound":
            return self.env._("Customer Payment")
        return self.env._("Payments")

    def _allow_to_remove_reviews(self, values):
        if values.get(self._state_field) == "rejected":
            return True
        return super()._allow_to_remove_reviews(values)
