# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Server methods for Desk and the REST API: the same for a person and an agent, under the caller's permissions."""
from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import flt

from czech_accounting.bank.statement_import import import_statement
from czech_accounting.integrations.ares import AresError, fetch_subject
from czech_accounting.vat.invoices import account, lock_company

DEFAULT_EXPENSE_ACCOUNT = "518"
PAYABLE_ACCOUNT = "321"


@frappe.whitelist()
def lookup_ares(ico: str):
    """Company data from ARES for an IČO, as a suggestion for the Customer / Supplier form; never writes."""
    if not (frappe.has_permission("Customer", "read") or frappe.has_permission("Supplier", "read")):
        frappe.throw(_("You need read permission on Customer or Supplier to look up ARES."), frappe.PermissionError)
    try:
        return fetch_subject(ico)
    except AresError as e:
        frappe.throw(_(e.template).format(*e.args_), title=_("ARES"))


@frappe.whitelist()
def import_bank_statement(bank_account: str, file_url: str):
    """Import an uploaded statement (camt.053 XML or CSV) to a bank account; importing it again duplicates nothing."""
    file = frappe.get_doc("File", {"file_url": file_url})
    file.check_permission("read")
    content = file.get_content()
    return import_statement(bank_account, file.file_name or file_url, content if isinstance(content, bytes) else content.encode())


@frappe.whitelist()
def import_received_invoice(invoice):
    """Create a draft Purchase Invoice from received-invoice data; the same invoice again returns the existing one
    (``duplicate: true``). The accountant submits it.

    invoice: company, supplier, bill_no, bill_date, currency, conversion_rate, vat_supply_type, vat_rate, duzp,
    date_received, vat_period, variable_symbol, file_sha256, items [{description, amount, account}].
    """
    if isinstance(invoice, str):
        invoice = json.loads(invoice)
    company = invoice.get("company") or frappe.defaults.get_global_default("company")
    if not company:
        frappe.throw(_("The invoice has no company and the site has no default company."), title=_("Invoice import"))
    frappe.has_permission("Company", "read", company, throw=True)
    frappe.has_permission("Purchase Invoice", "create",
                          doc=frappe.new_doc("Purchase Invoice", company=company, supplier=invoice["supplier"]), throw=True)
    # Lock the company before looking for an existing invoice: two concurrent imports of the same invoice then never
    # create a second liability. The lookups are locking reads (see czech_accounting.vat.invoices.lock_company).
    lock_company(company)
    conditions = [{"supplier": invoice["supplier"], "bill_no": invoice["bill_no"]}]
    if invoice.get("file_sha256"):
        conditions.insert(0, {"cz_file_hash": invoice["file_sha256"]})
    for condition in conditions:
        existing = frappe.db.get_value("Purchase Invoice", {"company": company, "docstatus": ["<", 2], "is_return": 0, **condition},
                                       "name", for_update=True)
        if existing:
            frappe.has_permission("Purchase Invoice", "read", existing, throw=True)
            return {"name": existing, "duplicate": True}
    company_currency = frappe.get_cached_value("Company", company, "default_currency")
    currency = invoice.get("currency") or company_currency
    rate = flt(invoice.get("conversion_rate"))
    if currency == company_currency:
        rate = rate or 1
    elif rate <= 0:
        frappe.throw(_("An invoice in {0} needs an exchange rate (conversion_rate); the rate is never guessed.").format(currency),
                     title=_("Invoice import"))
    accounts = {}
    for item in invoice["items"]:
        number = item.get("account") or DEFAULT_EXPENSE_ACCOUNT
        accounts[number] = accounts.get(number) or account(company, number)
        frappe.has_permission("Account", "read", accounts[number], throw=True)
    doc = frappe.get_doc({
        "doctype": "Purchase Invoice", "company": company, "supplier": invoice["supplier"], "bill_no": invoice["bill_no"],
        "bill_date": invoice["bill_date"], "posting_date": invoice.get("posting_date") or invoice.get("duzp") or invoice["bill_date"],
        "currency": currency, "conversion_rate": rate, "cz_vat_supply_type": invoice.get("vat_supply_type"),
        "cz_vat_rate": str(invoice.get("vat_rate") or 21), "cz_duzp": invoice.get("duzp"),
        "cz_date_received": invoice.get("date_received"), "cz_vat_period": invoice.get("vat_period"),
        "cz_variable_symbol": invoice.get("variable_symbol"), "cz_file_hash": invoice.get("file_sha256"),
        "credit_to": account(company, PAYABLE_ACCOUNT),
        "items": [{"item_name": i["description"], "description": i["description"], "qty": 1, "uom": "Nos", "rate": i["amount"],
                   "expense_account": accounts[i.get("account") or DEFAULT_EXPENSE_ACCOUNT]} for i in invoice["items"]],
    })
    doc.insert()
    return {"name": doc.name, "duplicate": False}
