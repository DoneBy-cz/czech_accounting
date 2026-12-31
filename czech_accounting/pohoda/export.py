# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Issued invoices and credit notes of a VAT period as a Pohoda import file, downloaded from the report
Řádky přiznání DPH by a company whose accountant still keeps the books in Pohoda.

The XML itself is built in ``czech_accounting.pohoda.data_pack``; this module reads the company and the invoices.
The invoices and the access checks are the ones of the report, so the file matches the VAT return. An invoice that
cannot be exported is left out only after the user confirmed it: ``check`` lists them, ``download`` takes the list back.
"""
from __future__ import annotations

import json
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, get_first_day, get_last_day

from czech_accounting.czech_accounting.report.radky_priznani_dph import radky_priznani_dph as report
from czech_accounting.pohoda import data_pack
from czech_accounting.vat.filing import FILING_ROLES, send_xml
from czech_accounting.vat.invoices import apply_rule
from czech_accounting.vat.rules import OUTPUT, VATRuleError


def _invoices_without_period(company: str, period: str) -> list[str]:
    """Invoices are selected by VAT period; one submitted without it (before the app was installed) would be missing."""
    first = f"{period}-01"
    return [d.name for d in report.read_all("Sales Invoice", {
        "company": company, "docstatus": 1, "cz_vat_period": ["is", "not set"],
        "posting_date": ["between", [get_first_day(first), get_last_day(first)]]}, ["name"])]


def _check_single_rate(doc):
    """The file takes the rate from the invoice; tax rows or items with another rate would get wrong VAT in Pohoda."""
    rates = {flt(t.rate) for t in doc.taxes if flt(t.tax_amount)}
    for item in doc.items:
        rates.update(flt(rate) for rate in json.loads(item.item_tax_rate or "{}").values())
    if rates - {0.0} - {flt(doc.cz_vat_rate)} or any(i.item_tax_template for i in doc.items):
        raise VATRuleError("Items with different VAT rates cannot be exported to Pohoda yet.")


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
    """One submitted Sales Invoice in the shape ``data_pack.data_pack_item`` expects."""
    doc = frappe.get_doc("Sales Invoice", name)
    if doc.is_opening == "Yes":
        raise VATRuleError("An opening balance is not exported, Pohoda already has the original invoice.")
    if not doc.cz_vat_period:
        raise VATRuleError("The invoice has no VAT period.")
    if cint(doc.is_debit_note):
        raise VATRuleError("A debit note cannot be exported to Pohoda.")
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
        # Not rounded_total: its zero means both "rounded to zero" and "rounding is off".
        "grand_total": doc.grand_total, "total": flt(doc.grand_total) + flt(doc.rounding_adjustment),
    }


def _company_ico(company: str) -> str:
    ico = cstr(frappe.db.get_value("Company", company, "cz_ico")).strip()
    if not ico:
        frappe.throw(_("Fill in the IČO on Company {0}; Pohoda checks that the file belongs to it.").format(company),
                     title=_("Pohoda export"))
    return ico


def _convert(company: str, period: str) -> tuple[list, dict[str, str]]:
    """The dataPack items of the period and the invoices that cannot be exported as ``{name: reason}``."""
    names = [d.name for direction, _table, rows in report.invoices(company, period) if direction == OUTPUT for d in rows]
    items, skipped = [], {}
    for name in names + _invoices_without_period(company, period):
        try:
            items.append(data_pack.data_pack_item(invoice_data(name, period)))
        except VATRuleError as e:
            skipped[name] = _(e.template).format(*e.args_)
    return items, skipped


def _cancelled(company: str, period: str, invoices: list[str]) -> list[dict]:
    """Cancelled invoices of the period and all those replaced by one of ``invoices``, back to the first of the chain.
    Pohoda may already have any of them from an earlier import and does not recognise the replacement, because it has
    another number. ``invoices`` are also the ones left out of the file: the user enters them in Pohoda by hand. Not
    opening balances, those are not entered there."""
    names = {d.name for d in report.read_all("Sales Invoice", {
        "company": company, "docstatus": 2, "cz_vat_period": period, "is_opening": ["!=", "Yes"]}, ["name"])}
    level = list(names) + frappe.get_all("Sales Invoice", pluck="name", filters={
        "name": ["in", invoices], "is_opening": ["!=", "Yes"]})
    while level:
        level = frappe.get_all("Sales Invoice", pluck="amended_from", filters={
            "name": ["in", level], "amended_from": ["is", "set"]})
        names.update(level)
    return [{"invoice": name, "replaced_by": _replacement(name)} for name in sorted(names)]


def _replacement(name: str) -> str | None:
    """The submitted invoice at the end of the chain of amendments, if there is one."""
    while amended := frappe.db.get_value("Sales Invoice", {"amended_from": name, "docstatus": [">", 0]}, ["name", "docstatus"]):
        name, docstatus = amended
        if docstatus == 1:
            return name
    return None


def _invoice_numbers(value) -> list[str]:
    """A list confirmed by the user, as JSON from the request."""
    try:
        names = frappe.parse_json(value)
    except ValueError:
        names = None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        frappe.throw(_("The confirmation must be a list of invoice numbers; start the download again from the report."),
                     title=_("Pohoda export"))
    return names


def pohoda_xml(company: str, period: str, confirmed=(), cancelled=()) -> tuple[str, bytes]:
    """File name and content. ``confirmed`` are the invoices the user agreed to leave out, ``cancelled`` the cancelled
    ones the user was told about."""
    items, skipped = _convert(company, period)
    ico = _company_ico(company)
    unconfirmed = [f"{name}: {reason}" for name, reason in skipped.items() if name not in confirmed]
    if unconfirmed:
        frappe.throw(_("These invoices would be missing from the file:") + "<br>"
                     + "<br>".join(map(frappe.utils.escape_html, unconfirmed)), title=_("Pohoda export"))
    unannounced = [row["invoice"] for row in _cancelled(company, period, [item.get("id") for item in items] + list(skipped))
                   if row["invoice"] not in cancelled]
    if unannounced:
        frappe.throw(_("These invoices are cancelled; start the download again from the report to see what to do with them:")
                     + "<br>" + "<br>".join(map(frappe.utils.escape_html, unannounced)), title=_("Pohoda export"))
    return f"Pohoda_{ico}_{period}.xml", apply_rule(data_pack.build, ico, items, f"ERPNext {period}")


@frappe.whitelist()
def check(company: str, period: str) -> dict:
    """What the user must know before the download: how many invoices the file will have, which will be missing and
    why, and which were cancelled."""
    frappe.only_for(FILING_ROLES)
    items, skipped = _convert(company, period)
    _company_ico(company)
    return {"count": len(items), "skipped": [{"invoice": name, "reason": reason} for name, reason in skipped.items()],
            "cancelled": _cancelled(company, period, [item.get("id") for item in items] + list(skipped))}


@frappe.whitelist()
def verify(company: str, period: str, confirmed: Any = "[]", cancelled: Any = "[]"):
    """Raises the error ``download`` would. The report calls it first, because the browser replaces the page with the
    response of a refused download."""
    frappe.only_for(FILING_ROLES)
    pohoda_xml(company, period, _invoice_numbers(confirmed), _invoice_numbers(cancelled))


@frappe.whitelist()
def download(company: str, period: str, confirmed: Any = "[]", cancelled: Any = "[]"):
    """Issued invoices and credit notes of a monthly VAT period as a Pohoda XML file download. ``confirmed`` and
    ``cancelled`` are JSON lists of the invoices ``check`` returned and the user confirmed."""
    frappe.only_for(FILING_ROLES)
    send_xml(*pohoda_xml(company, period, _invoice_numbers(confirmed), _invoice_numbers(cancelled)))
