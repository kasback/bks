from odoo.addons.bks_genex_export.hooks import apply_mass_action_restrictions


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID

    env = api.Environment(cr, SUPERUSER_ID, {})
    apply_mass_action_restrictions(env)