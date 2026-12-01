# -*- coding: utf-8 -*-
"""Supprime les ordres de paiement déjà enregistrés sur les règlements."""


def migrate(cr, version):
    cr.execute(
        """
        SELECT column_name
          FROM information_schema.columns
         WHERE table_name = 'account_payment'
           AND column_name IN (
                'bks_payment_order_attachment_id',
                'bks_fx_payment_order_attachment_id'
           )
        """
    )
    columns = [row[0] for row in cr.fetchall()]
    attachment_ids = []
    for column in columns:
        cr.execute(
            "SELECT %s FROM account_payment WHERE %s IS NOT NULL" % (column, column)
        )
        attachment_ids.extend(row[0] for row in cr.fetchall() if row[0])
    if attachment_ids:
        cr.execute(
            "DELETE FROM ir_attachment WHERE id IN %s",
            (tuple(attachment_ids),),
        )
    cr.execute(
        """
        DELETE FROM ir_attachment
         WHERE res_model = 'account.payment'
           AND (
                name LIKE 'Ordre_paiement_%%'
                OR name LIKE 'Ordre_paiement_etranger_%%'
           )
        """
    )
