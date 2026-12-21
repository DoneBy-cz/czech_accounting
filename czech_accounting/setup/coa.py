"""Apply the versioned Czech chart of accounts to a company.

A company's chart is fixed at creation, so a Czech company is created on any chart and then
switched to the Czech one here, before it has any transactions. Reuses ERPNext's own reset
(unset_existing_data) and create_charts(custom_chart=...) so we do not fork core. The Czech
Account Category records the chart references ship as fixtures and are synced by migrate.
"""
import json

import frappe
from frappe import _
from erpnext.accounts.doctype.account.chart_of_accounts.chart_of_accounts import create_charts
from erpnext.accounts.doctype.chart_of_accounts_importer.chart_of_accounts_importer import (
    set_default_accounts,
    unset_existing_data,
)

CHART_FILE = ("chart_of_accounts", "cz_coa.json")

# 548 Jiné provozní náklady — the Czech home for invoice rounding (zaokrouhlení na celé koruny).
# ERPNext needs a Round Off Account before it can post that rounding line, and its
# set_default_accounts cannot map one because the Czech chart has no account named "Round Off".
ROUND_OFF_ACCOUNT_NUMBER = "548"

# 389 Dohadné účty pasivní — goods or services received but not yet invoiced. ERPNext 16 refuses to
# submit a Purchase Invoice while the company has no "Stock Received But Not Billed" account, and
# set_default_accounts does not map one.
RECEIVED_NOT_BILLED_ACCOUNT_NUMBER = "389"

# apply_czech_coa deletes and rebuilds the company's accounts, so it must only run on a company
# with no bookkeeping yet: not merely no posted GL entries, but no transactional documents at
# all, since drafts (docstatus=0) reference accounts without creating GL entries.
TRANSACTIONAL_DOCTYPES = (
    "GL Entry",
    "Journal Entry",
    "Payment Entry",
    "Sales Invoice",
    "Purchase Invoice",
    "Stock Entry",
    "Delivery Note",
    "Purchase Receipt",
)


def load_cz_chart():
    """Load the versioned Czech chart tree shipped with the app."""
    with open(frappe.get_app_path("czech_accounting", *CHART_FILE), encoding="utf-8") as f:
        return json.load(f)


@frappe.whitelist()
def apply_czech_coa(company):
    """Build the Czech chart of accounts on a brand-new, un-configured company.

    Destructive (deletes and rebuilds the company's accounts), so it is restricted to an
    Accounts Manager with write access to the company and refuses to run once the company has
    any transactional documents.
    """
    frappe.only_for("Accounts Manager")
    if not isinstance(company, str) or not frappe.db.exists("Company", company):
        frappe.throw(_("Unknown company"))
    if not frappe.has_permission("Company", ptype="write", doc=company):
        raise frappe.PermissionError

    for doctype in TRANSACTIONAL_DOCTYPES:
        if frappe.db.count(doctype, {"company": company}):
            frappe.throw(
                _("Company {0} already has {1} records; refusing to rebuild its chart.").format(
                    company, doctype
                )
            )

    # ERPNext seeds a new Czech company with Item Tax Templates linked to its default accounts;
    # unset_existing_data deletes sales/purchase templates but not those, so the rebuild would
    # stop on a LinkExistsError. Remove the seeded templates first.
    from czech_accounting.setup.vat_templates import purge_default_tax_setup

    purge_default_tax_setup(company)
    unset_existing_data(company)
    create_charts(company, custom_chart=load_cz_chart()["tree"])
    set_default_accounts(company)
    set_round_off_account(company)
    set_received_not_billed_account(company)
    set_advance_account_types(company)
    frappe.db.commit()

    return {"company": company, "accounts": frappe.db.count("Account", {"company": company})}


def set_round_off_account(company):
    """Point the company's Round Off Account (and cost center) at 548 so rounded invoices post."""
    account = frappe.db.get_value(
        "Account",
        {"company": company, "account_number": ROUND_OFF_ACCOUNT_NUMBER, "is_group": 0},
        "name",
    )
    if not account:
        return
    frappe.db.set_value(
        "Company",
        company,
        {
            "round_off_account": account,
            "round_off_cost_center": frappe.get_cached_value("Company", company, "cost_center"),
        },
    )


def set_received_not_billed_account(company):
    """Point the company's Stock Received But Not Billed account at 389 so purchase invoices submit."""
    account = frappe.db.get_value(
        "Account",
        {"company": company, "account_number": RECEIVED_NOT_BILLED_ACCOUNT_NUMBER, "is_group": 0},
        "name",
    )
    if account and not frappe.get_cached_value("Company", company, "stock_received_but_not_billed"):
        frappe.db.set_value("Company", company, "stock_received_but_not_billed", account)


# ERPNext accepts a separate advance account only with the party type of the advance: 314 (advances
# paid, asset) is Payable, 324 (advances received, liability) is Receivable. Set after the company
# defaults, otherwise ERPNext could pick 324 as the default receivable account.
ADVANCE_ACCOUNT_TYPES = {"314": "Payable", "324": "Receivable"}


def set_advance_account_types(company=None):
    """Give the advance accounts 314 and 324 the account type ERPNext requires (all companies if None)."""
    for number, account_type in ADVANCE_ACCOUNT_TYPES.items():
        filters = {"account_number": number, "is_group": 0, "account_type": ("in", ("", None))}
        if company:
            filters["company"] = company
        for name in frappe.get_all("Account", filters, pluck="name"):
            frappe.db.set_value("Account", name, "account_type", account_type)


@frappe.whitelist()
def provision_czech_company(company):
    """Go-live in one call: build the Czech chart, then the Czech VAT setup.

    Wraps apply_czech_coa (chart) and setup_company_vat (DPH/PDP templates, cash/bank payment
    modes, and removal of ERPNext's seeded default VAT templates). Run once on a brand-new
    company. The permission and no-transactions gate is enforced by apply_czech_coa.
    """
    from czech_accounting.setup.vat_templates import setup_company_vat

    result = apply_czech_coa(company)
    setup_company_vat(company)
    return result


@frappe.whitelist()
def add_currency_accounts(company, currencies):
    """Receivable (311.XXX) and payable (321.XXX) accounts in foreign currencies, e.g. ``"EUR,USD"``.

    ERPNext posts an invoice in a foreign currency only to a party account in that currency. Each
    account sits next to its CZK twin with the same type. Idempotent.
    """
    frappe.only_for("Accounts Manager")
    if isinstance(currencies, str):
        currencies = [c.strip().upper() for c in currencies.split(",") if c.strip()]
    created = []
    for currency in currencies:
        if not frappe.db.exists("Currency", currency):
            frappe.throw(_("Unknown currency {0}").format(currency))
        for base in ("311", "321"):
            number = f"{base}.{currency}"
            if frappe.db.exists("Account", {"company": company, "account_number": number}):
                continue
            twin = frappe.get_doc("Account", frappe.db.get_value("Account", {"company": company, "account_number": base}, "name"))
            frappe.get_doc({
                "doctype": "Account", "company": company, "account_name": f"{twin.account_name} {currency}",
                "account_number": number, "parent_account": twin.parent_account, "account_type": twin.account_type,
                "account_currency": currency, "is_group": 0,
            }).insert(ignore_permissions=True)
            created.append(number)
    return created


@frappe.whitelist()
def set_company_defaults(company, defaults):
    """Set company defaults by account number, e.g. ``"default_income_account:602,default_expense_account:518"``.

    Values of Link fields to Account are account numbers of the company's chart; Check fields take 0/1.
    For company-specific configuration kept outside the app (deployment recipe, onboarding).
    """
    frappe.only_for("Accounts Manager")
    if isinstance(defaults, str):
        defaults = dict(item.split(":", 1) for item in defaults.split(",") if item.strip())
    meta = frappe.get_meta("Company")
    values = {}
    for field, value in defaults.items():
        field, value = field.strip(), str(value).strip()
        df = meta.get_field(field)
        if not df:
            frappe.throw(_("Company has no field {0}").format(field))
        if df.fieldtype == "Check":
            values[field] = int(value)
        elif df.fieldtype == "Link" and df.options == "Account":
            account = frappe.db.get_value("Account", {"company": company, "account_number": value, "is_group": 0}, "name")
            if not account:
                frappe.throw(_("Company {0} has no posting account {1}").format(company, value))
            values[field] = account
        else:
            frappe.throw(_("Field {0} is neither an account nor a check box").format(field))
    doc = frappe.get_doc("Company", company)
    doc.update(values)
    doc.save()
    return values

