# Copyright 2025 Spearhead - Ricardo Jara
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
{
    "name": "Payment Tier Validation",
    "summary": "Extends the functionality of Payment to "
    "support a tier validation process.",
    "version": "19.0.1.0.48",
    "category": "Accounting/Accounting",
    "website": "https://github.com/OCA/tier-validation",
    "author": "Odoo Community Association (OCA)",
    "license": "AGPL-3",
    "application": False,
    "installable": True,
    "depends": [
        "account",
        "base_import",
        "base_tier_validation",
        "rmg_l10n_ma_account",
    ],
    "assets": {
        "web.assets_backend": [
            "account_payment_tier_validation/static/src/js/payment_import_cog_menu.esm.js",
        ],
    },
    "data": [
        "security/payment_settlement_security.xml",
        "security/payment_model_access.xml",
        "security/ir.model.access.csv",
        "data/tier_definition.xml",
        "data/payment_method_foreign.xml",
        "views/account_journal_views.xml",
        "wizard/bks_payment_validate_wizard_views.xml",
        "wizard/bks_payment_cancel_wizard_views.xml",
        "views/account_payment_register_views.xml",
        "views/account_payment_action_views.xml",
        "views/account_payment_view.xml",
        "views/account_move_views.xml",
    ],
}
