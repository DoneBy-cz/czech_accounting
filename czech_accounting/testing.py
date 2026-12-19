# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Test fixtures shared by the app's integration tests.

Tests must not depend on whatever company happens to exist on the site: CI starts from a
fresh site. ``before_tests`` completes the setup wizard when needed and provisions one Czech
test company (Czech chart of accounts + VAT setup); tests read it via ``test_company()``.
Tests that sum a whole VAT period create their own company with ``new_czech_company()`` so
documents from other tests or earlier runs never leak into the totals.
"""
from decimal import Decimal

import frappe
from frappe.utils import getdate, nowdate

TEST_COMPANY = "CZ Test s.r.o."
TEST_ABBR = "CZT"
# Fixed dates in the tests are in this year; the current year is created too.
TEST_YEARS = (2026,)


def before_tests():
    frappe.clear_cache()
    if not frappe.db.get_single_value("System Settings", "setup_complete"):
        _complete_setup_wizard()
    test_company()
    frappe.db.commit()  # noqa: fixtures must survive the per-test rollbacks


def test_company() -> str:
    """Name of the provisioned Czech test company, created on first use."""
    if not frappe.db.exists("Company", TEST_COMPANY):
        _create_company(TEST_COMPANY, TEST_ABBR)
    _ensure_fiscal_years()
    return TEST_COMPANY


def new_czech_company(tag: str) -> str:
    """A fresh provisioned Czech company, e.g. for tests that sum a whole VAT period."""
    name = f"CZ Test {tag} s.r.o."
    if not frappe.db.exists("Company", name):
        _create_company(name, f"T{tag}"[:10])
    _ensure_fiscal_years()
    return name


def _create_company(name: str, abbr: str):
    frappe.get_doc({
        "doctype": "Company", "company_name": name, "abbr": abbr, "country": "Czech Republic",
        "default_currency": "CZK", "chart_of_accounts": "Standard", "create_chart_of_accounts_based_on": "Standard Template",
    }).insert(ignore_permissions=True)
    _provision(name)
    frappe.db.commit()  # noqa


def _complete_setup_wizard():
    from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

    year = getdate(nowdate()).year
    setup_complete({
        "language": "English", "country": "Czech Republic", "timezone": "Europe/Prague", "currency": "CZK",
        "full_name": "Test Účetní", "email": "test-ucetni@example.com", "password": "Test-Ucetni-2026",
        "company_name": TEST_COMPANY, "company_abbr": TEST_ABBR, "chart_of_accounts": "Standard",
        "fy_start_date": f"{year}-01-01", "fy_end_date": f"{year}-12-31", "setup_demo": 0,
    })
    _provision(TEST_COMPANY)


def _provision(company: str):
    from czech_accounting.setup.coa import provision_czech_company

    provision_czech_company(company)


def _ensure_fiscal_years():
    for year in {*TEST_YEARS, getdate(nowdate()).year}:
        if not frappe.db.exists("Fiscal Year", {"year_start_date": f"{year}-01-01"}):
            frappe.get_doc({"doctype": "Fiscal Year", "year": str(year), "year_start_date": f"{year}-01-01",
                            "year_end_date": f"{year}-12-31"}).insert(ignore_permissions=True)


# --- Document builders --------------------------------------------------------

def account(company: str, number: str) -> str:
    return frappe.db.get_value("Account", {"company": company, "account_number": number}, "name")


def party_currency_account(company: str, kind: str, currency: str) -> str:
    """A receivable (311) or payable (321) account in a foreign currency, as an accountant sets it up in ERPNext."""
    base = "311" if kind == "Customer" else "321"
    number = f"{base}.{currency}"
    if not account(company, number):
        template = frappe.get_doc("Account", account(company, base))
        frappe.get_doc({"doctype": "Account", "company": company, "account_name": f"{template.account_name} {currency}",
                        "account_number": number, "parent_account": template.parent_account, "account_type": template.account_type,
                        "account_currency": currency, "is_group": 0}).insert(ignore_permissions=True)
    return account(company, number)


def supplier(name: str, tax_id: str | None = None, currency: str | None = None, company: str | None = None) -> str:
    if not frappe.db.exists("Supplier", name):
        doc = frappe.get_doc({"doctype": "Supplier", "supplier_name": name, "supplier_group": frappe.db.get_value(
            "Supplier Group", {"is_group": 0}, "name"), "tax_id": tax_id, "default_currency": currency})
        if currency and company:
            doc.append("accounts", {"company": company, "account": party_currency_account(company, "Supplier", currency)})
        doc.insert(ignore_permissions=True)
    return name


def customer(name: str, currency: str | None = None, company: str | None = None) -> str:
    if not frappe.db.exists("Customer", name):
        doc = frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_type": "Company",
                              "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
                              "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"), "default_currency": currency})
        if currency and company:
            doc.append("accounts", {"company": company, "account": party_currency_account(company, "Customer", currency)})
        doc.insert(ignore_permissions=True)
    return name


def purchase_invoice(company, supplier_, bill_no, bill_date, amount, supply_type, rate=21, currency="CZK", conversion_rate=1,
                     duzp=None, received=None, period=None, expense="518", submit=True, edit=None, **extra):
    credit_to = (party_currency_account(company, "Supplier", currency) if currency != "CZK" else account(company, "321"))
    doc = frappe.get_doc({
        "doctype": "Purchase Invoice", "company": company, "supplier": supplier_, "bill_no": bill_no, "bill_date": bill_date,
        "posting_date": extra.pop("posting_date", bill_date), "set_posting_time": 1, "currency": currency,
        "conversion_rate": conversion_rate, "cz_vat_supply_type": supply_type, "cz_vat_rate": str(rate), "cz_duzp": duzp,
        "cz_date_received": received, "cz_vat_period": period, "credit_to": credit_to,
        "items": [{"item_name": "Služba", "description": "Služba", "qty": 1, "rate": amount, "uom": "Nos",
                   "expense_account": account(company, expense)}], **extra})
    if edit:
        edit(doc)
    doc.insert()
    if submit:
        doc.submit()
    return doc


def sales_invoice(company, customer_, posting_date, amount, supply_type, rate=21, currency="CZK", conversion_rate=1,
                  duzp=None, period=None, submit=True, **extra):
    debit_to = (party_currency_account(company, "Customer", currency) if currency != "CZK" else account(company, "311"))
    doc = frappe.get_doc({
        "doctype": "Sales Invoice", "company": company, "customer": customer_, "posting_date": posting_date, "set_posting_time": 1,
        "due_date": posting_date, "currency": currency, "conversion_rate": conversion_rate, "cz_vat_supply_type": supply_type,
        "cz_vat_rate": str(rate), "cz_duzp": duzp, "cz_vat_period": period, "debit_to": debit_to,
        "items": [{"item_name": "Služba", "description": "Služba", "qty": 1, "rate": amount, "uom": "Nos",
                   "income_account": account(company, "602")}], **extra})
    doc.insert()
    if submit:
        doc.submit()
    return doc


def gl(doctype: str, name: str) -> dict:
    """Net turnover by account number: {number: (debit, credit)} in company currency, without cancelled rows."""
    out: dict[str, list[Decimal]] = {}
    for e in frappe.get_all("GL Entry", filters={"voucher_type": doctype, "voucher_no": name, "is_cancelled": 0},
                            fields=["account", "debit", "credit"]):
        number = frappe.db.get_value("Account", e.account, "account_number")
        s = out.setdefault(number, [Decimal(0), Decimal(0)])
        s[0] += Decimal(str(e.debit))
        s[1] += Decimal(str(e.credit))
    return {k: (a, b) for k, (a, b) in out.items() if a or b}


def amounts(expected: dict) -> dict:
    return {k: (Decimal(str(a)), Decimal(str(b))) for k, (a, b) in expected.items()}
