# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Company setup helpers: currency party accounts and defaults by account number."""
import frappe
from frappe.tests import IntegrationTestCase

from czech_accounting.setup.coa import add_currency_accounts, set_company_defaults
from czech_accounting.testing import account, new_czech_company


class TestCompanySetup(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = new_czech_company(frappe.generate_hash(length=6).upper())

    def test_provisioned_company_can_post_purchases(self):
        self.assertEqual(frappe.db.get_value("Company", self.company, "stock_received_but_not_billed"), account(self.company, "389"))

    def test_currency_accounts_are_created_once(self):
        self.assertEqual(add_currency_accounts(self.company, "EUR"), ["311.EUR", "321.EUR"])
        self.assertEqual(add_currency_accounts(self.company, "EUR"), [])
        self.assertEqual(frappe.db.get_value("Account", account(self.company, "321.EUR"), ["account_currency", "account_type"]),
                         ("EUR", "Payable"))

    def test_defaults_by_account_number(self):
        set_company_defaults(self.company, "default_income_account:602,default_expense_account:518,"
                                           "default_advance_paid_account:314,default_advance_received_account:324,"
                                           "book_advance_payments_in_separate_party_account:1")
        self.assertEqual(frappe.db.get_value("Company", self.company, ["default_income_account", "default_expense_account",
                                                                       "book_advance_payments_in_separate_party_account"]),
                         (account(self.company, "602"), account(self.company, "518"), 1))
        with self.assertRaises(frappe.ValidationError):
            set_company_defaults(self.company, "default_income_account:999999")
