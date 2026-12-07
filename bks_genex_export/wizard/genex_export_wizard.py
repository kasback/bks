import base64
import io
import re
import zipfile
from copy import copy
from datetime import datetime

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import file_path

from odoo.addons.bks_genex_export.models.docx_template_utils import (
    render_docx_template,
)
from odoo.addons.bks_genex_export.models.xlsx_template_utils import (
    save_workbook_preserve_template,
)

try:
    import openpyxl
    from openpyxl.styles import Font
except ImportError as err:
    openpyxl = None
    _openpyxl_import_error = err
else:
    _openpyxl_import_error = None

_BKS_MOVE_GENEX_STATES = ("posted",)

GENEX_JVTICKET_HEADERS = (
    "COMP_CODE",
    "BRANCH_CODE",
    "CURRENCY_CODE",
    "GL_CODE",
    "CIF_SUB_NO",
    "SL_NO",
    "DEAL",
    "CLIENT",
    "VENDOR",
    "CV_AMOUNT",
    "FC_AMOUNT",
    "EXCH_RATE",
    "VALUE_DATE",
    "HEAD_DESC",
    "TR_CODE",
    "JV_TYPE",
    "TRANS_DATE",
    "DESCRIPTION",
    "ACC_REFERENCE",
    "processed",
    "COST_CENTER",
    "JV_REF",
    "LINK_TO_RJV_TICKET",
    "EMPTY",
    "VAT_CODE",
    "DIV_CODE",
    "DEPT_CODE",
    "Référence de lettrage",
)

_VDM_TEMPLATE_PATH = "bks_genex_export/static/src/templates/MODEL_VDM.xlsx"
_OV_TEMPLATE_PATH = "bks_genex_export/static/src/templates/MODEL_OV.docx"
_OV_FX_TEMPLATE_PATH = "bks_genex_export/static/src/templates/MODEL_OV_ETRANGER.docx"

_FR_UNDER_20 = (
    "ZERO", "UN", "DEUX", "TROIS", "QUATRE", "CINQ", "SIX", "SEPT", "HUIT",
    "NEUF", "DIX", "ONZE", "DOUZE", "TREIZE", "QUATORZE", "QUINZE", "SEIZE",
    "DIX SEPT", "DIX HUIT", "DIX NEUF",
)
_FR_TENS = (
    "", "", "VINGT", "TRENTE", "QUARANTE", "CINQUANTE", "SOIXANTE",
    "SOIXANTE", "QUATRE VINGT", "QUATRE VINGT",
)


def _fr_under_100(number):
    if number < 20:
        return _FR_UNDER_20[number]
    tens, units = divmod(number, 10)
    if tens == 7 or tens == 9:
        base = _FR_TENS[tens]
        rest = _fr_under_100(10 + units) if tens == 7 else _FR_UNDER_20[10 + units]
        link = " ET " if units == 1 and tens == 7 else " "
        return "%s%s%s" % (base, link, rest)
    if units == 0:
        return _FR_TENS[tens] + ("S" if tens == 8 else "")
    if units == 1 and tens < 8:
        return "%s ET UN" % _FR_TENS[tens]
    return "%s %s" % (_FR_TENS[tens], _FR_UNDER_20[units])


def _fr_under_1000(number):
    if number < 100:
        return _fr_under_100(number)
    hundreds, rest = divmod(number, 100)
    hundred = "CENT" if hundreds == 1 else "%s CENT" % _FR_UNDER_20[hundreds]
    if rest == 0 and hundreds > 1:
        hundred += "S"
    if rest == 0:
        return hundred
    return "%s %s" % (hundred, _fr_under_100(rest))


def _fr_integer(number):
    if number == 0:
        return "ZERO"
    parts = []
    millions, rest = divmod(number, 1_000_000)
    if millions:
        parts.append("UN MILLION" if millions == 1 else "%s MILLIONS" % _fr_under_1000(millions))
    thousands, rest = divmod(rest, 1000)
    if thousands:
        parts.append("MILLE" if thousands == 1 else "%s MILLE" % _fr_under_1000(thousands))
    if rest:
        parts.append(_fr_under_1000(rest))
    return " ".join(parts)


def _amount_words(amount, currency):
    rounded = currency.round(amount)
    units = int(rounded)
    cents = int(round((rounded - units) * 100))
    unit_label = (currency.currency_unit_label or currency.name or "DEVISE").upper()
    subunit = (currency.currency_subunit_label or "CENTIME").upper()
    if units > 1 and not unit_label.endswith("S"):
        unit_label += "S"
    if cents != 1 and not subunit.endswith("S"):
        subunit += "S"
    return "%s %s ET %s %s" % (
        _fr_integer(units),
        unit_label,
        _fr_integer(cents),
        subunit,
    )


class BksGenexExportWizard(models.TransientModel):
    _name = "bks.genex.export.wizard"
    _description = "Export fichier GENEX"

    date_from = fields.Date(string="Du", required=True)
    date_to = fields.Date(string="Au", required=True)
    journal_ids = fields.Many2many("account.journal", string="Journaux")
    move_ids = fields.Many2many(
        comodel_name="account.move",
        relation="bks_genex_export_wizard_move_rel",
        column1="wizard_id",
        column2="move_id",
        string="Écritures à exporter",
        help="Retirez les lignes à exclure de l'export GENEX.",
    )
    payment_ids = fields.Many2many(
        comodel_name="account.payment",
        relation="bks_genex_export_wizard_payment_rel",
        column1="wizard_id",
        column2="payment_id",
        string="Paiements à exporter",
    )
    move_to_export_count = fields.Integer(
        string="Nombre d'écritures",
        compute="_compute_move_to_export_count",
    )
    payment_to_export_count = fields.Integer(
        string="Nombre de paiements",
        compute="_compute_move_to_export_count",
    )
    file_data = fields.Binary(string="Fichier VDM (Excel)", readonly=True)
    file_name = fields.Char(string="Nom du fichier VDM", readonly=True)
    ov_file_data = fields.Binary(string="Fichier OV (Word)", readonly=True)
    ov_file_name = fields.Char(string="Nom du fichier OV", readonly=True)
    ov_fx_file_data = fields.Binary(string="OV à l'étranger", readonly=True)
    ov_fx_file_name = fields.Char(string="Nom OV à l'étranger", readonly=True)
    bks_payment_export = fields.Boolean(
        string="Export depuis paiements",
        default=lambda self: bool(self.env.context.get("bks_genex_payment_export")),
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        active_model = self.env.context.get("active_model")
        active_ids = self.env.context.get("active_ids") or []
        if active_model == "account.payment" and active_ids:
            payments = self.env["account.payment"].browse(active_ids)
            payments = payments._bks_filter_genex_export_payments()
            if not payments:
                raise UserError(
                    _(
                        "Aucun paiement en mode virement bancaire sélectionné "
                        "pour l'export iMal."
                    )
                )
            payments._bks_check_genex_export_eligibility()
            res["payment_ids"] = [(6, 0, payments.ids)]
            res["bks_payment_export"] = True
            dates = payments.mapped("date")
            if dates:
                res["date_from"] = min(dates)
                res["date_to"] = max(dates)
        elif active_model == "account.move" and active_ids:
            moves = self.env["account.move"].browse(active_ids).filtered(
                lambda m: m.state in _BKS_MOVE_GENEX_STATES and not m.genex_exported
            )
            res["move_ids"] = [(6, 0, moves.ids)]
            dates = moves.mapped("date")
            if dates:
                res["date_from"] = min(dates)
                res["date_to"] = max(dates)
        if not res.get("date_from"):
            today = fields.Date.context_today(self)
            res["date_from"] = today.replace(day=1)
            res["date_to"] = today
        if (
            not res.get("bks_payment_export")
            and "move_ids" in fields_list
            and not res.get("move_ids")
        ):
            res["move_ids"] = [
                (6, 0, self._search_moves_for_criteria(res).ids)
            ]
        return res

    @api.model
    def _search_moves_for_criteria(self, vals=None):
        vals = vals or {}
        date_from = vals.get("date_from")
        date_to = vals.get("date_to")
        if not date_from or not date_to:
            return self.env["account.move"]
        journal_ids = vals.get("journal_ids")
        if journal_ids and journal_ids[0][0] == 6:
            journal_id_list = journal_ids[0][2]
        else:
            journal_id_list = []
        domain = [
            ("date", ">=", date_from),
            ("date", "<=", date_to),
            ("company_id", "in", self.env.companies.ids),
            ("state", "in", _BKS_MOVE_GENEX_STATES),
            ("genex_exported", "=", False),
        ]
        if journal_id_list:
            domain.append(("journal_id", "in", journal_id_list))
        return self.env["account.move"].search(domain, order="date, name, id")

    def _domain_moves_for_criteria(self):
        self.ensure_one()
        domain = [
            ("date", ">=", self.date_from),
            ("date", "<=", self.date_to),
            ("company_id", "in", self.env.companies.ids),
            ("state", "in", _BKS_MOVE_GENEX_STATES),
            ("genex_exported", "=", False),
        ]
        if self.journal_ids:
            domain.append(("journal_id", "in", self.journal_ids.ids))
        return domain

    def _is_payment_genex_export(self):
        self.ensure_one()
        return self.bks_payment_export

    def action_reload_moves(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(_("La date de début doit être antérieure à la date de fin."))
        if self._is_payment_genex_export():
            raise UserError(
                _("Actualisez la sélection depuis la liste des paiements.")
            )
        moves = self.env["account.move"].search(
            self._domain_moves_for_criteria(), order="date, name, id"
        )
        self.move_ids = [(6, 0, moves.ids)]
        return self._reopen_wizard()

    @api.depends("move_ids", "payment_ids")
    def _compute_move_to_export_count(self):
        for wizard in self:
            wizard.move_to_export_count = len(wizard.move_ids)
            wizard.payment_to_export_count = len(wizard.payment_ids)

    def _reopen_wizard(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "view_mode": "form",
            "res_id": self.id,
            "target": "new",
            "name": (
                _("Exporter paiement")
                if self.bks_payment_export
                else _("Export GENEX")
            ),
        }

    def _get_moves(self, raise_if_empty=True):
        self.ensure_one()
        moves = self.move_ids
        already = moves.filtered("genex_exported")
        if already:
            raise UserError(
                _(
                    "Certaines écritures sont déjà exportées GENEX : %(names)s",
                    names=", ".join(already.mapped("name")[:10]),
                )
            )
        invalid_state = moves.filtered(lambda m: m.state not in _BKS_MOVE_GENEX_STATES)
        if invalid_state:
            raise UserError(
                _(
                    "Seules les écritures comptabilisées peuvent être "
                    "exportées GENEX : %(names)s",
                    names=", ".join(invalid_state[:10].mapped("display_name")),
                )
            )
        moves = moves.filtered(lambda m: not m.genex_exported)
        if not moves and raise_if_empty:
            raise UserError(_("Aucune écriture à exporter."))
        return moves

    def _get_payments(self, raise_if_empty=True):
        self.ensure_one()
        payments = self.payment_ids._bks_filter_genex_export_payments()
        payments._bks_check_genex_export_eligibility()
        already = payments.filtered("genex_exported")
        if already:
            raise UserError(
                _(
                    "Certains paiements sont déjà exportés GENEX : %(names)s",
                    names=", ".join(already.mapped("display_name")[:10]),
                )
            )
        if not payments and raise_if_empty:
            raise UserError(_("Aucun paiement à exporter."))
        return payments

    @staticmethod
    def _gl_code(account, company=None):
        """GL_CODE = code Odoo standard du compte (numérique si possible)."""
        if company:
            account = account.with_company(company)
        code = (account.code or "").strip()
        if code.isdigit():
            return int(code)
        return code

    def _account_has_genex_nomenclature(self, account, company):
        account = account.with_company(company)
        return bool(
            account.genex_agency_code
            and account.genex_currency_code
            and (account.code or "").strip()
        )

    def _genex_account_columns(self, line, company):
        """BRANCH_CODE, CURRENCY_CODE, GL_CODE, CIF_SUB_NO, SL_NO.

        Priorité : nomenclature du compte (agence, devise, code, CIF, séquence).
        Sinon repli analytique / société / partenaire (legacy).
        """
        account = line.account_id.with_company(company)
        if self._account_has_genex_nomenclature(account, company):
            return {
                "BRANCH_CODE": account.genex_agency_code,
                "CURRENCY_CODE": account.genex_currency_code,
                "GL_CODE": self._gl_code(account, company),
                "CIF_SUB_NO": account.genex_cif or 0,
                "SL_NO": account.genex_sequence or 0,
            }
        partner = line.move_id.partner_id
        cif = partner.genex_cif or 0 if partner else 0
        currency_code = company.genex_currency_code or 504
        return {
            "BRANCH_CODE": self._agency_code(line, company),
            "CURRENCY_CODE": currency_code,
            "GL_CODE": self._gl_code(account, company),
            "CIF_SUB_NO": cif,
            "SL_NO": 1 if cif else 0,
        }

    def _agency_code(self, line, company):
        account = line.account_id
        if account.genex_agency_code:
            return account.genex_agency_code
        distribution = line.analytic_distribution or {}
        if distribution:
            account_ids = [int(aid) for aid in distribution if str(aid).isdigit()]
            analytics = self.env["account.analytic.account"].browse(account_ids).exists()
            for analytic in analytics:
                if analytic.genex_agency_code:
                    return analytic.genex_agency_code
        return company.genex_default_agency_code or 1000

    def _payment_display_reference(self, payment):
        return (
            payment.name
            or payment.payment_reference
            or payment.memo
            or payment.display_name
        )

    def _payment_invoice_reference(self, payment):
        bills = payment.reconciled_bill_ids or payment.invoice_ids.filtered(
            lambda move: move.move_type in ("in_invoice", "in_refund")
        )
        names = [name for name in bills.mapped("name") if name and name != "/"]
        if names:
            return " / ".join(names)
        return self._payment_display_reference(payment)

    def _short_reference(self, move, payment=None):
        fnp = move._bks_genex_fnp_record()
        if fnp:
            reception = move._bks_genex_reception_reference()
            base = fnp.name or (move.ref or move.name or "")
            if reception:
                return "%s %s" % (base, reception)
            return base
        if payment:
            pay_ref = self._payment_display_reference(payment)
            if pay_ref:
                return str(pay_ref).split()[0][:32]
        ref = (move.ref or move.payment_reference or move.name or "").strip()
        if not ref:
            return move.name or ""
        return ref.split()[0][:32]

    def _jv_ref(self, move):
        reception = move._bks_genex_reception_reference()
        if reception:
            return reception[:32]
        ref = (move.ref or move.payment_reference or move.name or "").strip()
        return ref.split()[0][:32] if ref else (move.name or "")[:32]

    def _long_label(self, move):
        if move.move_type in ("in_invoice", "in_refund"):
            return move._bks_genex_description()
        fnp = move._bks_genex_fnp_record()
        if fnp and move._bks_genex_reception_reference():
            if fnp.reversal_move_id and fnp.reversal_move_id == move:
                return _("Extourne %s — réception %s") % (
                    fnp.name,
                    fnp.picking_id.name,
                )[:255]
            return _("FNP %s — réception %s") % (fnp.name, fnp.picking_id.name)[:255]
        ref = self._short_reference(move)
        partner = move.partner_id.name or ""
        invoice_no = move.name or move.ref or ""
        desc = (
            move.narration
            or move.invoice_origin
            or move.ref
            or (move.line_ids[:1].name if move.line_ids else "")
            or ""
        )
        if isinstance(desc, str):
            desc = re.sub(r"<[^>]+>", " ", desc)
        desc = " ".join(str(desc).split())
        parts = [p for p in (ref, partner, f"FN°{invoice_no}", desc) if p]
        return " ".join(parts)[:255]

    def _line_rows(self, move, company):
        rows = []
        jv_type = company.genex_ec_type or 500
        company_code = company.genex_company_code or 1
        head_desc = self._short_reference(move)
        jv_ref = self._jv_ref(move)
        lettrage_ref = move._bks_genex_reconciliation_reference()[:64]
        long_label = self._long_label(move)
        move_date = move.date
        rib = move._get_genex_rib()

        lines = move.line_ids.filtered(
            lambda line: line.display_type
            not in ("line_section", "line_subsection", "line_note")
            and line.account_id
        )
        for line in lines:
            account = line.account_id.with_company(company)
            amount_mad = line.balance
            if company.currency_id.is_zero(amount_mad):
                continue
            amount_currency = None
            rate = None
            if (
                line.currency_id
                and line.currency_id != company.currency_id
                and not line.currency_id.is_zero(line.amount_currency)
            ):
                amount_currency = line.amount_currency
                if line.currency_rate:
                    rate = line.currency_rate

            genex_keys = self._genex_account_columns(line, company)
            rows.append(
                {
                    "COMP_CODE": company_code,
                    **genex_keys,
                    "CV_AMOUNT": amount_mad,
                    "FC_AMOUNT": amount_currency,
                    "EXCH_RATE": rate,
                    "VALUE_DATE": move_date,
                    "HEAD_DESC": head_desc,
                    "JV_TYPE": jv_type,
                    "TRANS_DATE": move_date,
                    "DESCRIPTION": long_label,
                    "ACC_REFERENCE": rib,
                    "JV_REF": jv_ref,
                    "LINK_TO_RJV_TICKET": 0,
                    "Référence de lettrage": lettrage_ref or None,
                }
            )
        return rows

    @staticmethod
    def _genex_cell_value(value):
        if value is False or value is True:
            return None
        return value

    @staticmethod
    def _export_timestamp():
        return datetime.now().strftime("%Y%m%d_%H%M%S")

    @staticmethod
    def _vdm_batch_reference(export_date):
        return "VDM %02d %02d" % (export_date.month, export_date.year % 100)

    def _store_filestore_attachment(self, filename, raw_bytes, mimetype):
        return self.env["ir.attachment"].create(
            {
                "name": filename,
                "type": "binary",
                "raw": raw_bytes,
                "mimetype": mimetype,
            }
        )

    @staticmethod
    def _sanitize_rib(rib):
        return re.sub(r"[\s\-]", "", str(rib or ""))[:24]

    def _load_vdm_template_workbook(self):
        if not openpyxl:
            raise UserError(
                _("Bibliothèque Python openpyxl requise : %s") % _openpyxl_import_error
            )
        path = file_path(_VDM_TEMPLATE_PATH)
        return openpyxl.load_workbook(path)

    def _build_vdm_workbook(self, payments):
        company = payments[:1].company_id if payments else self.env.company
        export_date = fields.Date.context_today(self)
        wb = self._load_vdm_template_workbook()
        ws = wb.active
        agency = company.genex_vdm_agency_code or "1000"
        vdm_ref = self._vdm_batch_reference(export_date)
        ws.cell(row=3, column=1, value=export_date.strftime("%d/%m/%y"))
        ws.cell(row=3, column=2, value=company.genex_vdm_bank_code or 362)
        ws.cell(row=3, column=3, value=agency)
        ws.cell(row=3, column=4, value=company.genex_vdm_remitter_rib or "")
        ws.cell(row=3, column=5, value=company.genex_vdm_rib_key or "")
        ws.cell(row=3, column=6, value=company.genex_vdm_convention_ref or "")
        ws.cell(row=3, column=7, value=vdm_ref)

        first_data_row = 6
        sum_template_row = 7
        count_template_row = 8
        max_col = 7
        row_styles = {
            template_row: (
                [copy(ws.cell(template_row, col)._style) for col in range(1, max_col + 1)],
                ws.row_dimensions[template_row].height,
            )
            for template_row in (first_data_row, sum_template_row, count_template_row)
        }

        def apply_row_style(target_row, template_row):
            styles, height = row_styles[template_row]
            for col, style in enumerate(styles, start=1):
                cell = ws.cell(target_row, col)
                cell.value = None
                cell._style = copy(style)
            ws.row_dimensions[target_row].height = height

        for idx, payment in enumerate(payments):
            row = first_data_row + idx
            apply_row_style(row, first_data_row)
            rib = self._sanitize_rib(
                payment.partner_bank_id.sanitized_acc_number
                or payment.partner_bank_id.acc_number
            )
            ws.cell(row=row, column=1, value=payment.amount)
            ws.cell(
                row=row,
                column=2,
                value=self._payment_invoice_reference(payment) or None,
            )
            ws.cell(row=row, column=3, value=362)
            ws.cell(row=row, column=4, value=int(agency) if str(agency).isdigit() else agency)
            ws.cell(row=row, column=5, value=rib or None)
            ws.cell(row=row, column=6, value=payment.partner_id.name or "")

        last_row = first_data_row + max(len(payments), 1) - 1
        sum_row = last_row + 1
        count_row = last_row + 2
        apply_row_style(sum_row, sum_template_row)
        apply_row_style(count_row, count_template_row)
        if payments:
            ws.cell(sum_row, 1).value = f"=SUM(A{first_data_row}:A{last_row})"
            ws.cell(count_row, 1).value = f"=COUNT(A{first_data_row}:A{last_row})"
        else:
            apply_row_style(first_data_row, first_data_row)
            ws.cell(sum_row, 1).value = 0
            ws.cell(count_row, 1).value = 0
        ws.cell(count_row, 2).value = "NBR DE LIGNES "
        return wb

    def _build_ov_doc(self, payments, export_date):
        company = payments[:1].company_id if payments else self.env.company
        total = sum(payments.mapped("amount"))
        count = len(payments)
        rib_display = (
            company.genex_ov_debit_rib_display
            or "362 780 93 6990 8 000 643 572 74."
        ).strip()
        replacements = {
            "{{OV_DATE}}": export_date.strftime("%d/%m/%y"),
            "{{OV_REF}}": self._vdm_batch_reference(export_date),
            "{{OV_RIB}}": rib_display,
            "{{OV_COUNT}}": str(count),
            "{{OV_TOTAL}}": "%s DHS" % int(round(total)),
        }
        template_path = file_path(_OV_TEMPLATE_PATH)
        return render_docx_template(template_path, replacements)

    def _foreign_currency_payments(self, payments):
        return payments.filtered(
            lambda payment: payment.currency_id != payment.company_id.currency_id
        )

    def _fx_gl_cif_seq(self, payment):
        account = payment.outstanding_account_id
        gl = (account.code or "369908")[:6] if account else "369908"
        cif = getattr(account, "genex_cif", 0) or 10000001
        seq = getattr(account, "genex_sequence", 0) or 1
        return "GL %s   CIF %s    SEQ %03d" % (gl, cif, seq)

    def _fx_object(self, payment):
        reference = self._payment_invoice_reference(payment) or payment.name or ""
        memo = (payment.memo or payment.payment_reference or "").strip()
        if memo and memo not in reference:
            return "F°%s - %s" % (reference, memo)
        return "F°%s" % reference

    def _build_ov_foreign_doc(self, payment):
        company = payment.company_id
        bank = payment.partner_bank_id
        bank_partner = bank.bank_id if bank else False
        address = " ".join(
            part
            for part in (
                bank_partner.name if bank_partner else "",
                bank_partner.street if bank_partner else "",
                bank_partner.city if bank_partner else "",
            )
            if part
        )
        pay_date = payment.date or fields.Date.context_today(self)
        replacements = {
            "{{FX_DATE}}": pay_date.strftime("%d/%m/%Y"),
            "{{FX_REF}}": "OV %s BKS/%s" % (payment.name or "", pay_date.year),
            "{{FX_COMPANY}}": company.name or "",
            "{{FX_RIB}}": (
                company.genex_ov_debit_rib_display
                or "362 780 93 6990 8 000 643 572 74"
            ).strip().rstrip("."),
            "{{FX_GL_CIF_SEQ}}": self._fx_gl_cif_seq(payment),
            "{{FX_CURRENCY}}": (payment.currency_id.full_name or payment.currency_id.name or "").upper(),
            "{{FX_CURRENCY_CODE}}": (payment.currency_id.name or "").upper(),
            "{{FX_AMOUNT}}": "%.2f" % payment.amount,
            "{{FX_AMOUNT_WORDS}}": _amount_words(payment.amount, payment.currency_id),
            "{{FX_BENEFICIARY}}": payment.partner_id.name or "",
            "{{FX_IBAN}}": (bank.acc_number if bank else "") or "",
            "{{FX_BANK}}": address,
            "{{FX_SWIFT}}": (bank_partner.bic if bank_partner else "") or "",
            "{{FX_OBJECT}}": self._fx_object(payment),
        }
        return render_docx_template(file_path(_OV_FX_TEMPLATE_PATH), replacements)

    def _build_ov_foreign_bundle(self, payments, timestamp):
        docs = []
        for payment in payments:
            safe_name = re.sub(r"[^\w.-]+", "_", payment.name or "paiement")
            docs.append(
                (
                    "ODOO_OV_ETRANGER_%s.docx" % safe_name,
                    self._build_ov_foreign_doc(payment),
                )
            )
        if len(docs) == 1:
            return docs[0]
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, raw in docs:
                archive.writestr(name, raw)
        return "ODOO_OV_ETRANGER_%s.zip" % timestamp, buffer.getvalue()

    def _build_jvticket_workbook(self, moves):
        if not openpyxl:
            raise UserError(
                _("Bibliothèque Python openpyxl requise : %s") % _openpyxl_import_error
            )
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        company = moves[:1].company_id if moves else self.env.company
        header_font = Font(bold=True)
        ws.cell(row=1, column=1, value=company.genex_company_code or 1)
        ws.cell(row=2, column=1, value=company.genex_default_agency_code or 1000)
        ws.cell(row=2, column=2, value="GENEX_JVTICKET")
        for col, title in enumerate(GENEX_JVTICKET_HEADERS, start=1):
            cell = ws.cell(row=4, column=col, value=title)
            cell.font = header_font

        row_idx = 5
        for move in moves:
            for row in self._line_rows(move, move.company_id):
                for col, key in enumerate(GENEX_JVTICKET_HEADERS, start=1):
                    value = row.get(key)
                    if isinstance(value, datetime):
                        value = value.date()
                    ws.cell(
                        row=row_idx,
                        column=col,
                        value=self._genex_cell_value(value),
                    )
                row_idx += 1
        # Marqueur de fin de fichier (modèle DAS_GENEX_JVTICKET : ligne vide puis <EOF>)
        ws.cell(row=row_idx + 1, column=1, value="<EOF>")
        return wb

    @staticmethod
    def _payment_bank_code(payment):
        journal = payment.journal_id
        bank = journal.bank_account_id
        if bank and bank.bank_id and bank.bank_id.bic:
            return bank.bank_id.bic
        if journal.code:
            return journal.code
        return ""

    def _payment_settlement_mode_label(self, payment):
        field = payment._fields.get("l10n_ma_reports_payment_method")
        code = payment.l10n_ma_reports_payment_method
        if field and code:
            labels = dict(field._description_selection(payment.env))
            label = labels.get(code)
            if label:
                return label
        if payment.payment_method_line_id:
            return payment.payment_method_line_id.name or ""
        return ""

    def action_export_genex(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(_("La date de début doit être antérieure à la date de fin."))

        ts = self._export_timestamp()
        if self._is_payment_genex_export():
            payments = self._get_payments()
            export_date = fields.Date.context_today(self)
            wb = self._build_vdm_workbook(payments)
            xlsx_name = "ODOO_IMAL_REGLEMENTS_%s.xlsx" % ts
            xlsx_raw = save_workbook_preserve_template(
                wb, file_path(_VDM_TEMPLATE_PATH)
            )
            xlsx_mimetype = (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            self._store_filestore_attachment(xlsx_name, xlsx_raw, xlsx_mimetype)
            domestic = payments - self._foreign_currency_payments(payments)
            foreign = self._foreign_currency_payments(payments)
            values = {
                "file_data": base64.b64encode(xlsx_raw),
                "file_name": xlsx_name,
                "ov_file_data": False,
                "ov_file_name": False,
                "ov_fx_file_data": False,
                "ov_fx_file_name": False,
            }
            if domestic:
                ov_name = "ODOO_OV_REGLEMENTS_%s.docx" % ts
                ov_raw = self._build_ov_doc(domestic, export_date)
                self._store_filestore_attachment(
                    ov_name,
                    ov_raw,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
                values.update(
                    {
                        "ov_file_data": base64.b64encode(ov_raw),
                        "ov_file_name": ov_name,
                    }
                )
            if foreign:
                fx_name, fx_raw = self._build_ov_foreign_bundle(foreign, ts)
                fx_mimetype = (
                    "application/zip"
                    if fx_name.endswith(".zip")
                    else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                )
                self._store_filestore_attachment(fx_name, fx_raw, fx_mimetype)
                values.update(
                    {
                        "ov_fx_file_data": base64.b64encode(fx_raw),
                        "ov_fx_file_name": fx_name,
                    }
                )
            payments._mark_genex_exported()
            self.write(values)
        else:
            moves = self._get_moves()
            wb = self._build_jvticket_workbook(moves)
            filename = "ODOO_GENEX_%s.xlsx" % ts
            buffer = io.BytesIO()
            wb.save(buffer)
            raw = buffer.getvalue()
            self._store_filestore_attachment(
                filename,
                raw,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            moves._mark_genex_exported()
            self.write(
                {
                    "file_data": base64.b64encode(raw),
                    "file_name": filename,
                    "ov_file_data": False,
                    "ov_file_name": False,
                }
            )
        return self._reopen_wizard()
