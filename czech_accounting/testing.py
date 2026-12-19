# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Test fixtures shared by the app's integration tests.

Tests must not depend on whatever company happens to exist on the site: CI starts from a
fresh site. ``before_tests`` completes the setup wizard when needed and provisions one Czech
test company (Czech chart of accounts + VAT setup); tests read it via ``test_company()``.
"""
import frappe
from frappe.utils import getdate, nowdate

TEST_COMPANY = "CZ Test s.r.o."
TEST_ABBR = "CZT"


def before_tests():
    frappe.clear_cache()
    if not frappe.db.get_single_value("System Settings", "setup_complete"):
        _complete_setup_wizard()
    test_company()
    frappe.db.commit()  # noqa: fixtures must survive the per-test rollbacks


def test_company() -> str:
    """Name of the provisioned Czech test company, created on first use."""
    if frappe.db.exists("Company", TEST_COMPANY):
        return TEST_COMPANY
    frappe.get_doc({
        "doctype": "Company", "company_name": TEST_COMPANY, "abbr": TEST_ABBR, "country": "Czech Republic",
        "default_currency": "CZK", "chart_of_accounts": "Standard", "create_chart_of_accounts_based_on": "Standard Template",
    }).insert(ignore_permissions=True)
    _provision(TEST_COMPANY)
    _ensure_fiscal_year(TEST_COMPANY)
    frappe.db.commit()  # noqa
    return TEST_COMPANY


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


def _ensure_fiscal_year(company: str):
    year = getdate(nowdate()).year
    name = frappe.db.get_value("Fiscal Year", {"year_start_date": f"{year}-01-01"}, "name")
    if not name:
        frappe.get_doc({"doctype": "Fiscal Year", "year": str(year), "year_start_date": f"{year}-01-01",
                        "year_end_date": f"{year}-12-31"}).insert(ignore_permissions=True)
