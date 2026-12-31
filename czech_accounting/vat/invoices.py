# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Invoice hooks: Czech VAT defaults, tax rows by supply type, VAT period and duplicate guard.

Rules apply only to companies with the Czech chart of accounts (account 343.200 exists); other
companies on the same site are untouched. The rules themselves live in
``czech_accounting.vat.rules``; this module only connects them to ERPNext documents.
"""
from __future__ import annotations

import json

import frappe
from erpnext.stock.get_item_details import NOT_APPLICABLE_TAX
from frappe import _
from frappe.utils import cint, flt

from czech_accounting.printing import correction_reason, is_tax_document
from czech_accounting.vat import rules

INPUT_VAT_ACCOUNT = "343.100"
OUTPUT_VAT_ACCOUNT = "343.200"


def is_czech_company(company: str | None) -> bool:
    return bool(company) and bool(frappe.db.exists("Account", {"company": company, "account_number": OUTPUT_VAT_ACCOUNT}))


def account(company: str, number: str) -> str:
    name = frappe.db.get_value("Account", {"company": company, "account_number": number, "is_group": 0}, "name")
    if not name:
        frappe.throw(_("Company {0} has no posting account {1}; install the Czech chart of accounts.").format(company, number))
    return name


def apply_rule(function, *args):
    try:
        return function(*args)
    except rules.VATRuleError as e:
        frappe.throw(_(e.template).format(*e.args_), title=_("VAT"))


def _expected_rows(doc, direction: str) -> list[dict]:
    return apply_rule(rules.expected_tax_rows, direction, doc.cz_vat_supply_type, cint(doc.cz_vat_rate or 21))


def _fill_or_check_tax_rows(doc, direction: str):
    """An empty tax table is filled from the supply type; a filled one is only checked."""
    if not doc.get("taxes"):
        for row in _expected_rows(doc, direction):
            values = {k: v for k, v in row.items() if k != "account_number"}
            doc.append("taxes", values | {"account_head": account(doc.company, row["account_number"]),
                                          "description": f"DPH {row['rate']:g} %"})
        return
    check_tax_rows(doc, direction)


def check_tax_rows(doc, direction: str):
    """Effective tax rows and items must match the supply type: another row type, rate or an item
    rate override would post a different tax. Zero-rate rows (the "DPH 0 %" templates) post nothing
    and are ignored. On a sales invoice the prices may include VAT and an item may have its own rate
    (Item Tax Template); ``cz_vat_rate`` is then the rate of the items without one."""
    sale = direction == rules.OUTPUT

    def key(account_number, add_deduct, charge_type, rate, included, category):
        return (account_number or "", add_deduct or "Add", charge_type, flt(rate), cint(included), category or "Total")

    actual = sorted(key(frappe.get_cached_value("Account", t.account_head, "account_number"), t.get("add_deduct_tax"),
                        t.charge_type, t.rate, 0 if sale else t.get("included_in_print_rate"), t.get("category"))
                    for t in doc.get("taxes") or [] if flt(t.rate) or flt(t.get("tax_amount")))
    expected = sorted(key(x["account_number"], x.get("add_deduct_tax"), x["charge_type"], x["rate"], 0, x.get("category"))
                      for x in _expected_rows(doc, direction))
    if actual != expected:
        frappe.throw(_("The tax rows do not match the VAT supply type and rate (account, charge type, rate, category, add/deduct). "
                       "Clear them and they are filled in from the supply type."), title=_("VAT"))
    taxes = doc.get("taxes") or []
    if sale and any(cint(t.get("dont_recompute_tax")) for t in taxes):
        # ERPNext then keeps no tax per item, from which the return is calculated.
        frappe.throw(_("The VAT must be calculated by the system; remove Dont Recompute Tax (dont_recompute_tax) from the tax row."),
                     title=_("VAT"))
    rates = {t.account_head: flt(t.rate) for t in taxes}
    if len(rates) < len(taxes):
        # ERPNext keeps the rates of an item by account, so the last row would set the rate of both.
        frappe.throw(_("There is more than one tax row with the same account; keep only the one with the VAT rate."), title=_("VAT"))
    for item in doc.get("items") or []:
        if sale and flt(item.rate) and not flt(item.qty) and any(cint(t.get("included_in_print_rate")) for t in taxes):
            # ERPNext does not take the VAT out of the price of such a row and adds it once more.
            frappe.throw(_("Row {0} has quantity 0 and a price including VAT. For a price reduction enter quantity -1 and the amount "
                           "of the reduction as the rate.").format(item.idx), title=_("VAT"))
        own = json.loads(item.get("item_tax_rate") or "{}")
        if sale and item.get("item_tax_template") and doc.cz_vat_supply_type in (rules.DOMESTIC, rules.OUT_OF_SCOPE):
            _check_item_rate(doc, item, own, rates)
            continue
        # ERPNext fills item_tax_rate with the tax rows' rates; another rate or account is an override.
        override = {k: flt(v) for k, v in own.items() if rates.get(k) != flt(v)}
        if item.get("item_tax_template") or override:
            frappe.throw(_("Row {0} overrides the VAT rate; the rate is set by the invoice's VAT supply type.").format(item.idx),
                         title=_("VAT"))


def _check_item_rate(doc, item, own: dict, rates: dict):
    """An item's own rate on a sales invoice: a valid VAT rate, or "not applicable" for what is not subject to VAT.

    0 % is refused on a taxed invoice: there is no such Czech rate, and it does not say whether the item is exempt
    (which line of the return) or not subject to VAT (no line)."""
    output_vat = account(doc.company, OUTPUT_VAT_ACCOUNT)
    taxed = rules.regime(rules.OUTPUT, doc.cz_vat_supply_type).taxed
    for head, rate in own.items():
        if head != output_vat:
            if rates.get(head) != flt(rate):
                frappe.throw(_("Row {0}: its Item Tax Template must use only the output VAT account {1}.").format(item.idx, output_vat),
                             title=_("VAT"))
        elif rate == NOT_APPLICABLE_TAX or not taxed and not flt(rate):
            continue
        elif not taxed:
            frappe.throw(_("Row {0} has a VAT rate, but the invoice's VAT supply type has no VAT.").format(item.idx), title=_("VAT"))
        elif not flt(rate):
            frappe.throw(_("Row {0} has 0 % VAT on a taxed invoice. For an item not subject to VAT tick Not Applicable in its "
                           "Item Tax Template; put an exempt supply on an invoice of its own.").format(item.idx), title=_("VAT"))
        else:
            apply_rule(rules.rate_key, rate)


def _check_credited_rates(doc):
    """A credit note corrects the VAT at the rate of the original supply (§ 42 of the VAT Act). A row linked to a row of the
    original invoice has its rate; a row without the link has a rate that is on the original invoice."""
    if not doc.is_return or not doc.return_against or doc.cz_vat_supply_type != rules.DOMESTIC:
        return
    original = frappe.db.get_value("Sales Invoice", doc.return_against, ["cz_vat_supply_type", "cz_vat_rate"], as_dict=True)
    if original.cz_vat_supply_type != rules.DOMESTIC:
        return
    output_vat = account(doc.company, OUTPUT_VAT_ACCOUNT)

    def rate_of(item, invoice):
        rate = json.loads(item.item_tax_rate or "{}").get(output_vat, invoice.cz_vat_rate or 21)
        return rate if rate == NOT_APPLICABLE_TAX else flt(rate)

    credited = {item.name: rate_of(item, original) for item in frappe.get_all(
        "Sales Invoice Item", {"parent": doc.return_against}, ["name", "item_tax_rate"])}
    for item in doc.items:
        linked = credited.get(item.sales_invoice_item)
        if rate_of(item, doc) not in ([linked] if linked else credited.values()):
            frappe.throw(_("Row {0} is credited at another VAT rate than it has on the original invoice {1}. Credit it at the original "
                           "rate; if that was wrong, issue a new invoice with the right one.").format(item.idx, doc.return_against),
                         title=_("VAT"))


def _common(doc, direction: str) -> bool:
    if not doc.get("cz_vat_supply_type"):
        return False
    apply_rule(rules.regime, direction, doc.cz_vat_supply_type)
    apply_rule(rules.rate_key, doc.cz_vat_rate or 21)
    _fill_or_check_tax_rows(doc, direction)
    return True


def _no_tax_amount(doc):
    if any(flt(t.base_tax_amount) for t in doc.get("taxes") or []):
        frappe.throw(_("A VAT supply type without VAT must not have a tax row with an amount."), title=_("VAT"))


# --- Purchase Invoice ---------------------------------------------------------

def _posting_date_of_credit_note(doc):
    """ERPNext copies the posting date of the original invoice, so it must not set the tax point of self-assessed VAT.
    A domestic credit note is refused later without the date of receipt; the other supply types have no line in the return."""
    supply_type = doc.cz_vat_supply_type
    if not supply_type or apply_rule(rules.regime, rules.INPUT, supply_type).self_assessed:
        frappe.throw(_("Enter the date of the supplier's credit note or the date it was received; the posting date may be "
                       "copied from the original invoice and would put the credit note into its VAT period."), title=_("VAT"))
    return doc.posting_date


def before_validate_purchase_invoice(doc, method=None):
    if not is_czech_company(doc.company):
        return
    if cint(doc.is_return):
        doc.cz_duzp = doc.cz_duzp or doc.bill_date or doc.cz_date_received or _posting_date_of_credit_note(doc)
    else:
        doc.cz_duzp = doc.cz_duzp or doc.bill_date or doc.posting_date
    doc.cz_variable_symbol = rules.variable_symbol(doc.cz_variable_symbol or doc.bill_no)
    if not _common(doc, rules.INPUT):
        return
    if not doc.cz_vat_period:
        doc.cz_vat_period = apply_rule(rules.earliest_period, rules.INPUT, doc.cz_vat_supply_type, doc.cz_duzp, doc.cz_date_received)


def validate_purchase_invoice(doc, method=None):
    if not is_czech_company(doc.company):
        return
    supply_type = doc.get("cz_vat_supply_type")
    if supply_type:
        check_tax_rows(doc, rules.INPUT)
        if not rules.regime(rules.INPUT, supply_type).taxed:
            _no_tax_amount(doc)
        if supply_type == rules.DOMESTIC and not doc.cz_date_received:
            frappe.throw(_("Enter the date the invoice was received for a domestic supply with VAT deduction "
                           "(it sets the deduction period, § 73(2) of the VAT Act)."), title=_("VAT"))
        apply_rule(rules.validate_period, rules.INPUT, supply_type, doc.cz_vat_period, doc.cz_duzp, doc.cz_date_received,
                   bool(cint(doc.is_return)))
    _guard_duplicate_purchase_invoice(doc)


def _supplier_key(doc) -> str:
    tax_id = frappe.db.get_value("Supplier", doc.supplier, "tax_id") if doc.supplier else None
    return tax_id or doc.supplier or ""


def _guard_duplicate_purchase_invoice(doc):
    doc.cz_document_hash = ""
    if doc.get("is_return") or not doc.bill_no:
        # A credit note has its own number but refers to the original; only originals carry a fingerprint.
        if doc.get("is_return"):
            doc.cz_file_hash = ""
        return
    doc.cz_document_hash = rules.document_hash(_supplier_key(doc), doc.bill_no, doc.bill_date, doc.currency, doc.grand_total)
    lock_company(doc.company)
    others = {"company": doc.company, "docstatus": ["<", 2], "name": ["!=", doc.name or ""], "is_return": 0}
    # A supplier's invoice number is unique; a second invoice with the same supplier and number is a duplicate, not a new
    # liability. Checked here so the site-wide Accounts Settings.check_supplier_invoice_uniqueness need not be enabled.
    identities = [{"supplier": doc.supplier, "bill_no": doc.bill_no}, {"cz_document_hash": doc.cz_document_hash}]
    if doc.cz_file_hash:
        identities.append({"cz_file_hash": doc.cz_file_hash})
    for condition in identities:
        duplicate = frappe.db.get_value("Purchase Invoice", others | condition, "name", for_update=True)
        if duplicate:
            frappe.throw(_("This invoice is already recorded{0}; a second liability from the same invoice is not created.").format(
                visible_name(duplicate)), title=_("Duplicate"))


def visible_name(name: str, doctype: str = "Purchase Invoice") -> str:
    """Name another record only to a user who may read it; the duplicate check itself is unchanged."""
    return _(" as {0}").format(name) if frappe.has_permission(doctype, "read", name) else _(" (you may not read that record)")


def lock_company(company: str):
    """Serialise writes of one company's received invoices with a row lock on the company: otherwise two
    concurrent writes of the same invoice both pass the duplicate check before either is saved. The
    duplicate lookups after the lock must be locking reads (for_update): MariaDB otherwise reads the
    snapshot from the start of the transaction and does not see an invoice saved meanwhile. The lock is
    released at the end of the transaction."""
    frappe.db.get_value("Company", company, "name", for_update=True)


# --- Sales Invoice ------------------------------------------------------------

def before_validate_sales_invoice(doc, method=None):
    if not is_czech_company(doc.company):
        return
    doc.cz_duzp = doc.cz_duzp or doc.posting_date
    doc.cz_variable_symbol = rules.variable_symbol(doc.cz_variable_symbol or doc.name)
    if not _common(doc, rules.OUTPUT):
        return
    if not doc.cz_vat_period:
        doc.cz_vat_period = apply_rule(rules.earliest_period, rules.OUTPUT, doc.cz_vat_supply_type, doc.cz_duzp, None)


def validate_sales_invoice(doc, method=None):
    if not is_czech_company(doc.company) or not doc.get("cz_vat_supply_type"):
        return
    check_tax_rows(doc, rules.OUTPUT)
    _check_credited_rates(doc)
    if not rules.regime(rules.OUTPUT, doc.cz_vat_supply_type).taxed:
        _no_tax_amount(doc)
    apply_rule(rules.validate_period, rules.OUTPUT, doc.cz_vat_supply_type, doc.cz_vat_period, doc.cz_duzp, None,
               bool(cint(doc.is_return)))


def before_submit_invoice(doc, method=None):
    if is_czech_company(doc.company) and not doc.get("cz_vat_supply_type"):
        frappe.throw(_("Select the VAT supply type before submitting the invoice."), title=_("VAT"))
    # A consolidated credit note only posts POS returns, which are the documents for the customers.
    if (doc.doctype == "Sales Invoice" and doc.is_return and not doc.is_consolidated and is_czech_company(doc.company)
            and is_tax_document(doc) and not correction_reason(doc)):
        frappe.throw(_("Enter the reason for the correction in Remarks (remarks); a credit note must state it "
                       "(§ 45 (1) g of the VAT Act)."), title=_("VAT"))


# --- Payment Entry ------------------------------------------------------------

def before_validate_payment_entry(doc, method=None):
    """A payment without its own variable symbol takes the symbol of the first invoice it pays."""
    if doc.get("cz_variable_symbol") or not is_czech_company(doc.company):
        return
    for ref in doc.get("references") or []:
        if ref.reference_doctype in ("Purchase Invoice", "Sales Invoice") and ref.reference_name:
            symbol = frappe.db.get_value(ref.reference_doctype, ref.reference_name, "cz_variable_symbol")
            if symbol:
                doc.cz_variable_symbol = symbol
                return
