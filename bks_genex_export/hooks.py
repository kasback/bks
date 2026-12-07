# Copyright 2025 BKS
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl-3.0).

GENEX_BINDING_WHITELIST = frozenset(
    {
        "bks_genex_export.action_account_move_genex_export",
        "bks_genex_export.action_account_payment_genex_export",
    }
)

EXPLICIT_MASS_ACTION_XMLIDS = [
    "account.account_send_payment_receipt_by_email_action",
    "account.account_send_payment_receipt_by_email_action_multi",
]

PARTNER_MASS_ACTION_XMLIDS = [
    "base.action_partner_merge",
    "mail.action_partner_mass_mail",
    "sms.res_partner_act_window_sms_composer_multi",
    "sms.res_partner_act_window_sms_composer_single",
    "web.download_contact",
    "portal.partner_wizard_action_create_and_open",
    "account_reports.action_account_reports_customer_statements",
    "account_followup.action_account_reports_customer_statements_do_followup",
]

BOUND_MODELS = ("account.payment", "account.move")


def _action_xmlid(env, action):
    model_name = (
        action.type
        if action._name == "ir.actions.actions"
        else action._name
    )
    imd = env["ir.model.data"].sudo().search(
        [("model", "=", model_name), ("res_id", "=", action.id)],
        limit=1,
    )
    return f"{imd.module}.{imd.name}" if imd else None


def _set_mass_group(env, xmlid, group):
    action = env.ref(xmlid, raise_if_not_found=False)
    if not action or "group_ids" not in action._fields:
        return
    if set(action.group_ids.ids) == set(group.ids):
        return
    action.sudo().write({"group_ids": [(6, 0, group.ids)]})


def _concrete_action(env, action):
    return env[action.type].browse(action.id)


def _set_mass_group_record(env, action, group):
    concrete = _concrete_action(env, action)
    if "group_ids" not in concrete._fields:
        return
    if set(concrete.group_ids.ids) == set(group.ids):
        return
    concrete.sudo().write({"group_ids": [(6, 0, group.ids)]})


def apply_mass_action_restrictions(env):
    """Restrict bound actions; keep only GENEX exports public on payments / moves."""
    group = env.ref("bks_genex_export.group_bks_mass_accounting_actions")
    model_ids = [
        env["ir.model"]._get(name).id for name in BOUND_MODELS
    ]
    bound_actions = env["ir.actions.actions"].sudo().search(
        [("binding_model_id", "in", model_ids)]
    )
    for action in bound_actions:
        xmlid = _action_xmlid(env, action)
        if xmlid in GENEX_BINDING_WHITELIST:
            continue
        _set_mass_group_record(env, action, group)

    for xmlid in EXPLICIT_MASS_ACTION_XMLIDS + PARTNER_MASS_ACTION_XMLIDS:
        _set_mass_group(env, xmlid, group)


def post_init_hook(env):
    apply_mass_action_restrictions(env)