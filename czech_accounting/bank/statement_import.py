# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Import of a bank statement into Bank Transaction.

Every transaction carries a fingerprint, so importing the same statement again (or one with an
overlapping period) never creates a second transaction. Payments are not posted here: the
accountant reconciles them (Bank Reconciliation Tool or Payment Entry); the import only suggests
invoices by variable symbol.
"""
from __future__ import annotations

from decimal import Decimal

import frappe
from frappe import _

from czech_accounting.bank.statement import StatementError, parse
from czech_accounting.vat.invoices import visible_name


def _account_id(bank_account) -> str:
    return (bank_account.iban or bank_account.bank_account_no or bank_account.name).replace(" ", "").upper()


def suggestions(company: str, symbol: str, amount: Decimal) -> list[dict]:
    """Open invoices with the same variable symbol: incoming money looks for sales invoices, outgoing for purchase invoices."""
    if not symbol:
        return []
    doctype = "Sales Invoice" if amount > 0 else "Purchase Invoice"
    if not frappe.has_permission(doctype, "read"):
        return []  # Suggestions are a convenience; importing a statement does not require reading invoices.
    rows = frappe.get_list(doctype, filters={"company": company, "docstatus": 1, "cz_variable_symbol": symbol,
                                             "outstanding_amount": [">", 0]},
                           fields=["name", "outstanding_amount", "currency"])
    return [{"invoice": x.name, "doctype": doctype, "outstanding": x.outstanding_amount, "currency": x.currency} for x in rows]


def import_statement(bank_account: str, file_name: str, content: bytes) -> dict:
    frappe.has_permission("Bank Transaction", "create", throw=True)
    account = frappe.get_doc("Bank Account", bank_account)
    account.check_permission("read")
    frappe.has_permission("Bank Transaction", "create",
                          doc=frappe.new_doc("Bank Transaction", company=account.company, bank_account=account.name), throw=True)
    try:
        transactions = parse(content, file_name, _account_id(account))
    except StatementError as e:
        frappe.throw(_(e.template).format(*e.args_), title=_("The statement cannot be imported"))
    # One import per bank account at a time (row lock on the account), and the known fingerprints are read
    # with a locking read: MariaDB would otherwise read the snapshot from the start of the transaction and
    # miss transactions a concurrent import has just saved.
    frappe.db.get_value("Bank Account", account.name, "name", for_update=True)
    known = set(frappe.db.get_values("Bank Transaction", {"bank_account": account.name,
                                                         "cz_transaction_hash": ["in", [t.fingerprint for t in transactions]],
                                                         "docstatus": ["<", 2]}, "cz_transaction_hash", pluck=True, for_update=True))
    created, matches = 0, []
    for t in transactions:
        if t.fingerprint in known:
            continue
        doc = frappe.get_doc({
            "doctype": "Bank Transaction", "date": t.date, "bank_account": account.name, "company": account.company,
            "currency": t.currency, "deposit": float(t.amount) if t.amount > 0 else 0,
            "withdrawal": float(-t.amount) if t.amount < 0 else 0, "description": t.message,
            "reference_number": t.variable_symbol, "transaction_id": t.bank_reference or None,
            "bank_party_name": t.counterparty_name, "bank_party_account_number": t.counterparty_account,
            "cz_variable_symbol": t.variable_symbol, "cz_transaction_hash": t.fingerprint})
        doc.insert()
        doc.submit()
        created += 1
        found = suggestions(account.company, t.variable_symbol, t.amount)
        if found:
            matches.append({"transaction": doc.name, "variable_symbol": t.variable_symbol, "invoices": found})
        known.add(t.fingerprint)
    return {"read": len(transactions), "created": created, "skipped": len(transactions) - created, "matches": matches}


def validate_bank_transaction(doc, method=None):
    """A transaction with a fingerprint must not exist twice, not even when entered manually."""
    if not doc.get("cz_transaction_hash"):
        return
    # Same rule as the import: lock the bank account row, then a locking read, so two concurrent saves
    # of the same transaction cannot both pass (MariaDB would otherwise read its snapshot).
    if doc.bank_account:
        frappe.db.get_value("Bank Account", doc.bank_account, "name", for_update=True)
    duplicate = frappe.db.get_value("Bank Transaction", {"cz_transaction_hash": doc.cz_transaction_hash, "bank_account": doc.bank_account,
                                                        "docstatus": ["<", 2], "name": ["!=", doc.name or ""]}, "name",
                                    for_update=True)
    if duplicate:
        frappe.throw(_("This transaction is already imported{0}.").format(visible_name(duplicate, "Bank Transaction")),
                     title=_("Duplicate"))
