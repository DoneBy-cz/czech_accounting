# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Řádky přiznání DPH: DPHDP3 return lines for a monthly VAT period from submitted invoices.

The calculation is in czech_accounting.vat.return_lines; this report only reads the invoices.
"""
from __future__ import annotations

import re

import frappe
from frappe import _

from czech_accounting.vat import return_lines
from czech_accounting.vat.invoices import is_czech_company
from czech_accounting.vat.rules import INPUT, OUTPUT

DOCUMENT_TYPES = ((INPUT, "Purchase Invoice", "Purchase Taxes and Charges"), (OUTPUT, "Sales Invoice", "Sales Taxes and Charges"))


def _document(direction: str, doc, tax_table: str) -> dict:
    if not doc.cz_vat_supply_type:
        frappe.throw(_("Invoice {0} has no VAT supply type; set it, otherwise it would be missing from the return.").format(doc.name))
    # The tax is the sum of the added tax rows in CZK after the document discount (the amount ERPNext posts to the
    # ledger); the deducted self-assessment row is only the output-side counter entry. Sales tax rows are always added.
    added = " and add_deduct_tax = 'Add'" if direction == INPUT else ""
    tax = frappe.db.sql(
        f"select coalesce(sum(base_tax_amount_after_discount_amount), 0) from `tab{tax_table}` where parent = %s{added}", doc.name
    )[0][0]
    return {"direction": direction, "invoice": doc.name, "supply_type": doc.cz_vat_supply_type, "rate": doc.cz_vat_rate,
            "base": doc.base_net_total, "tax": tax}


def documents(company: str, period: str | None = None, invoice: str | None = None) -> list[dict]:
    """Submitted invoices of a period (or one invoice) in the shape return_lines.build expects."""
    frappe.has_permission("Company", "read", company, throw=True)
    if not is_czech_company(company):
        frappe.throw(_("Company {0} has no Czech chart of accounts; the report would show zeros instead of a return.").format(company))
    if not invoice and not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", period or ""):
        frappe.throw(_("Enter the VAT period as YYYY-MM, for example 2026-10."))
    out = []
    for direction, doctype, tax_table in DOCUMENT_TYPES:
        filters = {"company": company, "docstatus": 1}
        filters.update({"name": invoice} if invoice else {"cz_vat_period": period})
        fields = ["name", "cz_vat_supply_type", "cz_vat_rate", "base_net_total"]
        visible = frappe.get_list(doctype, filters=filters, fields=fields, limit_page_length=0)
        if len(visible) != frappe.db.count(doctype, filters):
            # A partial sum would look like a complete return; better none.
            frappe.throw(_("You may not read all {0} documents of this period; the return would be incomplete.").format(_(doctype)),
                         frappe.PermissionError)
        out.extend(_document(direction, d, tax_table) for d in visible)
    return out


def execute(filters=None):
    filters = frappe._dict(filters or {})
    docs = documents(filters.company, filters.period)
    result = return_lines.build(docs)
    columns = [
        {"label": _("Line"), "fieldname": "line", "fieldtype": "Int", "width": 70},
        {"label": _("Description"), "fieldname": "label", "fieldtype": "Data", "width": 380},
        {"label": _("Base (CZK)"), "fieldname": "base", "fieldtype": "Currency", "options": "CZK", "width": 130},
        {"label": _("Tax (CZK)"), "fieldname": "tax", "fieldtype": "Currency", "options": "CZK", "width": 130},
        {"label": _("Base in return"), "fieldname": "base_czk", "fieldtype": "Int", "width": 120},
        {"label": _("Tax in return"), "fieldname": "tax_czk", "fieldtype": "Int", "width": 120},
        {"label": _("Documents"), "fieldname": "count", "fieldtype": "Int", "width": 90},
    ]
    data = [{"line": n, "label": return_lines.LINE_LABELS.get(n, ""), **v} for n, v in result["lines"].items()]
    for n, value in result["totals"].items():
        data.append({"line": n, "label": return_lines.TOTAL_LABELS[n], "tax_czk": value})
    if filters.details:
        data.append({})
        for d in docs:
            data.append({"label": f"{d['invoice']} ({d['supply_type']}, {d['rate']} %)", "base": d["base"], "tax": d["tax"]})
    message = _("Unsupported lines (always 0 in this report): {0}.").format(", ".join(map(str, result["unsupported"])))
    return columns, data, message
