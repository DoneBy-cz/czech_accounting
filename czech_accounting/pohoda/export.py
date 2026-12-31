# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Issued invoices and credit notes of a VAT period as a Pohoda import file, downloaded from the report
Řádky přiznání DPH by a company whose accountant still keeps the books in Pohoda.

The XML itself is built in ``czech_accounting.pohoda.data_pack``; this module reads the company and the invoices.
The invoices and the access checks are the ones of the report, so the file matches the VAT return.
"""
from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, get_first_day, get_last_day

from czech_accounting.czech_accounting.report.radky_priznani_dph import radky_priznani_dph as report
from czech_accounting.pohoda import data_pack
from czech_accounting.vat.filing import FILING_ROLES, send_xml
from czech_accounting.vat.invoices import apply_rule
from czech_accounting.vat.rules import OUTPUT


def _check_no_invoice_is_left_out(company: str, period: str):
    """Invoices are selected by VAT period; one submitted without it (before the app was installed) would be missing."""
    first = f"{period}-01"
    names = frappe.get_all("Sales Invoice", pluck="name", order_by="name", filters={
        "company": company, "docstatus": 1, "cz_vat_period": ["is", "not set"],
        "posting_date": ["between", [get_first_day(first), get_last_day(first)]]})
    if names:
        frappe.throw(_("These invoices have no VAT period and would be missing from the file: {0}.").format(", ".join(names)),
                     title=_("Pohoda export"))


def _check_single_rate(doc):
    """The file takes the rate from the invoice; tax rows or items with another rate would get wrong VAT in Pohoda."""
    rates = {flt(t.rate) for t in doc.taxes if flt(t.tax_amount)}
    for item in doc.items:
        rates.update(flt(rate) for rate in json.loads(item.item_tax_rate or "{}").values())
    if rates - {0.0} - {flt(doc.cz_vat_rate)} or any(i.item_tax_template for i in doc.items):
        frappe.throw(_("Invoice {0} has items with different VAT rates, which cannot be exported to Pohoda yet; "
                       "enter it there by hand.").format(doc.name), title=_("Pohoda export"))


def _partner(doc) -> dict:
    partner = {"company": doc.customer_name or doc.customer, "dic": doc.tax_id,
               "ico": frappe.db.get_value("Customer", doc.customer, "cz_ico")}
    if doc.customer_address:
        address = frappe.db.get_value("Address", doc.customer_address,
                                      ["address_line1", "address_line2", "city", "pincode", "country"], as_dict=True)
        partner.update({
            "street": ", ".join(filter(None, (address.address_line1, address.address_line2))), "city": address.city,
            "zip": address.pincode, "country": cstr(frappe.db.get_value("Country", address.country, "code")).upper()})
    return partner


def invoice_data(name: str, period: str) -> dict:
    """One submitted Sales Invoice in the shape ``data_pack.build`` expects."""
    doc = frappe.get_doc("Sales Invoice", name)
    if cint(doc.is_debit_note):
        frappe.throw(_("Invoice {0} is a debit note, which cannot be exported to Pohoda; enter it there by hand.").format(name),
                     title=_("Pohoda export"))
    _check_single_rate(doc)
    original = frappe._dict()
    if cint(doc.is_return) and doc.return_against:
        original = frappe.db.get_value("Sales Invoice", doc.return_against, ["name", "cz_variable_symbol"], as_dict=True)
    return {
        "number": doc.name, "is_return": bool(cint(doc.is_return)), "original_number": original.name,
        "original_variable_symbol": original.cz_variable_symbol, "variable_symbol": doc.cz_variable_symbol,
        "issue_date": cstr(doc.posting_date), "duzp": cstr(doc.cz_duzp), "due_date": cstr(doc.due_date or doc.posting_date),
        # A credit note may belong to a later VAT period than its DUZP; Pohoda has a separate date for that.
        "vat_date": max(cstr(doc.cz_duzp), f"{period}-01"),
        "supply_type": doc.cz_vat_supply_type, "rate": doc.cz_vat_rate, "currency": doc.currency,
        "conversion_rate": doc.conversion_rate, "partner": _partner(doc),
        "items": [{"text": i.item_name or i.item_code, "qty": i.qty, "unit": i.uom, "amount": i.net_amount} for i in doc.items],
        # VAT from the tax rows, as in the VAT return: with prices including VAT the invoice's own sum may hide haléře.
        "net_total": doc.net_total, "tax": sum(flt(t.tax_amount_after_discount_amount) for t in doc.taxes),
        "rounding": doc.rounding_adjustment, "total": doc.rounded_total or doc.grand_total,
    }


def pohoda_xml(company: str, period: str) -> tuple[str, bytes]:
    names = [d.name for direction, _table, rows in report.invoices(company, period) if direction == OUTPUT for d in rows]
    _check_no_invoice_is_left_out(company, period)
    ico = cstr(frappe.db.get_value("Company", company, "cz_ico")).strip()
    if not ico:
        frappe.throw(_("Fill in the IČO on Company {0}; Pohoda checks that the file belongs to it.").format(company),
                     title=_("Pohoda export"))
    invoices = [invoice_data(name, period) for name in names]
    return f"Pohoda_{ico}_{period}.xml", apply_rule(data_pack.build, ico, invoices, f"ERPNext {period}")


@frappe.whitelist()
def download(company: str, period: str):
    """Issued invoices and credit notes of a monthly VAT period as a Pohoda XML file download."""
    frappe.only_for(FILING_ROLES)
    send_xml(*pohoda_xml(company, period))
