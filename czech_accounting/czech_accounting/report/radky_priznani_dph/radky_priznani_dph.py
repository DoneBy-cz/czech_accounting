# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Řádky přiznání DPH: DPHDP3 return lines for a monthly VAT period from submitted invoices.

The calculation is in czech_accounting.vat.return_lines; this report only reads the invoices.
"""
from __future__ import annotations

import json
import re

import frappe
from erpnext.stock.get_item_details import NOT_APPLICABLE_TAX
from frappe import _
from frappe.utils import flt

from czech_accounting.vat import return_lines
from czech_accounting.vat.invoices import is_czech_company
from czech_accounting.vat.rules import DOMESTIC, INPUT, OUTPUT

DOCUMENT_TYPES = ((INPUT, "Purchase Invoice", "Purchase Taxes and Charges"), (OUTPUT, "Sales Invoice", "Sales Taxes and Charges"))


def invoice_tax(direction: str, invoice: str, tax_table: str):
    """VAT of an invoice in CZK as it goes into the return.

    The tax is the sum of the added tax rows in CZK after the document discount (the amount ERPNext posts to the
    ledger); the deducted self-assessment row is only the output-side counter entry. Sales tax rows are always added.
    """
    added = " and add_deduct_tax = 'Add'" if direction == INPUT else ""
    return frappe.db.sql(
        f"select coalesce(sum(base_tax_amount_after_discount_amount), 0) from `tab{tax_table}` where parent = %s{added}", invoice
    )[0][0]


def document_line(direction: str, doc, tax_table: str) -> dict:
    """One invoice in the shape return_lines.build expects."""
    if not doc.cz_vat_supply_type:
        frappe.throw(_("Invoice {0} has no VAT supply type; set it, otherwise it would be missing from the return.").format(doc.name))
    return {"direction": direction, "invoice": doc.name, "supply_type": doc.cz_vat_supply_type, "rate": doc.cz_vat_rate,
            "base": doc.base_net_total, "tax": invoice_tax(direction, doc.name, tax_table)}


def document_lines(direction: str, doc, tax_table: str) -> list[dict]:
    """The invoice as one line per VAT rate; more than one only when items of a sale have their own rate.

    ERPNext keeps the base and tax of each item in Item Wise Tax Detail (company currency, after discounts). Items the
    tax does not apply to have no row there, so what is not subject to VAT stays out of the return. A detail that is
    incomplete or does not add up to the tax of the invoice stops the return: the difference would be missing silently.
    """
    line = document_line(direction, doc, tax_table)
    if direction == INPUT or doc.cz_vat_supply_type != DOMESTIC or not frappe.db.exists(
            "Sales Invoice Item", {"parent": doc.name, "item_tax_template": ["is", "set"]}):
        return [line]
    rates = frappe.db.sql("""select rate, sum(taxable_amount) as base, sum(amount) as tax from `tabItem Wise Tax Detail`
        where parenttype = 'Sales Invoice' and parent = %s and rate != 0 group by rate order by rate desc""", doc.name, as_dict=True)
    detailed = frappe.get_all("Item Wise Tax Detail", {"parenttype": "Sales Invoice", "parent": doc.name, "rate": ["!=", 0]}, pluck="item_row")
    missing = [item.idx for item in frappe.get_all("Sales Invoice Item", {"parent": doc.name}, ["name", "idx", "item_tax_rate"])
               if item.name not in detailed and NOT_APPLICABLE_TAX not in json.loads(item.item_tax_rate or "{}").values()]
    if missing or flt(sum(flt(rate.tax) for rate in rates) - flt(line["tax"]), 2):
        frappe.throw(_("The tax details per item (Item Wise Tax Detail) of invoice {0} are incomplete or do not match its VAT, so the "
                       "return would be wrong. Cancel the invoice and issue it again, or have the details repaired.").format(doc.name))
    return [{**line, **rate} for rate in rates]


def invoices(company: str, period: str | None = None, invoice: str | None = None,
             fields: dict | None = None) -> list[tuple[str, str, list]]:
    """Submitted invoices of a period (or one invoice) as ``[(direction, tax_table, rows)]``.

    Checks that the company is Czech and the user may read it and every invoice of the period: a partial sum would
    look like a complete filing. ``fields`` adds columns per doctype ({doctype: [fieldname]}).
    """
    frappe.has_permission("Company", "read", company, throw=True)
    if not is_czech_company(company):
        frappe.throw(_("Company {0} has no Czech chart of accounts; the report would show zeros instead of a return.").format(company))
    if not invoice and not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", period or ""):
        frappe.throw(_("Enter the VAT period as YYYY-MM, for example 2026-10."))
    out = []
    for direction, doctype, tax_table in DOCUMENT_TYPES:
        filters = {"company": company, "docstatus": 1}
        filters.update({"name": invoice} if invoice else {"cz_vat_period": period})
        columns = ["name", "cz_vat_supply_type", "cz_vat_rate", "base_net_total", *(fields or {}).get(doctype, ())]
        out.append((direction, tax_table, read_all(doctype, filters, columns)))
    return out


def read_all(doctype: str, filters: dict, fields: list[str]) -> list:
    """Documents matching the filters, or an error when the user may not read every one of them."""
    visible = frappe.get_list(doctype, filters=filters, fields=fields, order_by="posting_date asc, name asc", limit_page_length=0)
    if len(visible) != frappe.db.count(doctype, filters):
        frappe.throw(_("You may not read all {0} documents of this period; the return would be incomplete.").format(_(doctype)),
                     frappe.PermissionError)
    return visible


def documents(company: str, period: str | None = None, invoice: str | None = None) -> list[dict]:
    """Submitted invoices of a period (or one invoice) in the shape return_lines.build expects."""
    return [line for direction, tax_table, rows in invoices(company, period, invoice) for d in rows
            for line in document_lines(direction, d, tax_table)]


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
