# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Pohoda export from real ERPNext invoices: which invoices are in the file, their totals, refusals and access.

Expected values are written by hand; the company is new for every run, so the period is exact.
"""
import xml.etree.ElementTree as ET
from decimal import Decimal as D

import frappe
from frappe.tests import IntegrationTestCase

from czech_accounting.pohoda import data_pack, export
from czech_accounting.testing import customer, new_czech_company, sales_invoice

PERIOD = "2026-11"
ICO = "12345678"
NS = {"dat": data_pack.DAT, "inv": data_pack.INV, "typ": data_pack.TYP}


class TestPohodaExport(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

        tag = cls.tag = frappe.generate_hash(length=6).upper()
        cls.company = new_czech_company(tag)
        frappe.db.set_value("Company", cls.company, "cz_ico", ICO)
        czech = customer(f"Žluťoučký kůň {tag}", tax_id="CZ87654321")
        frappe.db.set_value("Customer", czech, "cz_ico", "87654321")
        address = frappe.get_doc({"doctype": "Address", "address_title": czech, "address_type": "Billing",
                                  "address_line1": "Příčná 12/3", "city": "Ústí nad Labem", "pincode": "400 01",
                                  "country": "Czech Republic", "links": [{"link_doctype": "Customer", "link_name": czech}]})
        address.insert(ignore_permissions=True)
        german = customer(f"Mueller {tag}", currency="EUR", company=cls.company, tax_id="DE999999999")

        # 1 234.50 + 21 % (259.245) = 1 493.75 (ERPNext), rounded to 1 494.
        cls.standard = sales_invoice(cls.company, czech, "2026-11-05", 1234.5, "Domestic", customer_address=address.name)
        # Three items with a document discount: 100 - 10 % = 90.00; 12 % = 10.80; total 100.80, rounded to 101.
        cls.reduced = sales_invoice(cls.company, czech, "2026-11-06", 33.33, "Domestic", rate=12, submit=False)
        for rate in (33.33, 33.34):
            row = cls.reduced.items[0].as_dict()
            cls.reduced.append("items", {k: row[k] for k in ("item_name", "description", "uom", "income_account")}
                               | {"qty": 1, "rate": rate})
        cls.reduced.apply_discount_on, cls.reduced.additional_discount_percentage = "Net Total", 10
        cls.reduced.save()
        cls.reduced.submit()
        cls.foreign = sales_invoice(cls.company, german, "2026-11-07", 250.25, "EU supply", currency="EUR",
                                    conversion_rate=24.305)
        cls.credit_note = make_sales_return(cls.standard.name)
        cls.credit_note.posting_date = cls.credit_note.due_date = cls.credit_note.cz_duzp = "2026-11-20"
        cls.credit_note.set_posting_time = 1
        cls.credit_note.items[0].rate = 100
        cls.credit_note.insert()
        cls.credit_note.submit()
        cls.draft = sales_invoice(cls.company, czech, "2026-11-08", 1, "Domestic", submit=False)
        cls.next_month = sales_invoice(cls.company, czech, "2026-12-01", 1000, "Domestic")
        frappe.db.commit()  # noqa: shared by the tests; tearDown rolls back what a test changes

    def tearDown(self):
        frappe.db.rollback()
        super().tearDown()

    def items(self):
        root = ET.fromstring(export.pohoda_xml(self.company, PERIOD)[1])
        return {item.get("id"): item for item in root}

    def test_file_has_the_invoices_of_the_period_and_their_totals(self):
        name, _xml = export.pohoda_xml(self.company, PERIOD)
        self.assertEqual(name, f"Pohoda_{ICO}_{PERIOD}.xml")
        items = self.items()
        self.assertEqual(list(items), [d.name for d in (self.standard, self.reduced, self.foreign, self.credit_note)])
        for doc, expected in ((self.standard, "1494"), (self.reduced, "101"), (self.foreign, "250.25"),
                              (self.credit_note, "-121")):
            total = sum(D(e.text) for tag in ("price", "priceVAT", "priceRound") for e in items[doc.name].iterfind(f".//typ:{tag}", NS))
            self.assertEqual((total, D(str(doc.rounded_total or doc.grand_total))), (D(expected), D(expected)), doc.name)

    def test_customer_and_link_of_the_credit_note(self):
        items = self.items()
        value = lambda doc, path: items[doc.name].find(f".//{path}", NS).text  # noqa: E731
        self.assertEqual([value(self.standard, f"typ:{t}") for t in ("company", "city", "street", "zip", "ico", "dic")],
                         [f"Žluťoučký kůň {self.tag}", "Ústí nad Labem", "Příčná 12/3", "400 01", "87654321", "CZ87654321"])
        self.assertEqual(value(self.standard, "typ:country/typ:ids"), "CZ")
        self.assertEqual(value(self.credit_note, "inv:symPar"), self.standard.cz_variable_symbol)
        self.assertEqual(value(self.credit_note, "inv:text"), f"Dobropis {self.credit_note.name} k faktuře {self.standard.name}")
        self.assertEqual(value(self.reduced, "inv:rateVAT"), "low")
        self.assertEqual(value(self.foreign, "typ:rate"), "24.305")

    def test_empty_period(self):
        with self.assertRaisesRegex(frappe.ValidationError, "no issued invoice"):
            export.pohoda_xml(self.company, "2026-01")

    def test_reverse_charge_stops_the_export(self):
        doc = sales_invoice(self.company, self.standard.customer, "2026-11-09", 500, "Reverse charge (§ 92)",
                            cz_reverse_charge_code="4")
        with self.assertRaisesRegex(frappe.ValidationError, doc.name):
            export.pohoda_xml(self.company, PERIOD)

    def test_items_with_another_vat_rate_stop_the_export(self):
        frappe.db.set_value("Sales Invoice Item", self.standard.items[0].name, "item_tax_rate", '{"343.200": 12}')
        with self.assertRaisesRegex(frappe.ValidationError, "different VAT rates"):
            export.pohoda_xml(self.company, PERIOD)

    def test_invoice_without_vat_period_stops_the_export(self):
        frappe.db.set_value("Sales Invoice", self.standard.name, "cz_vat_period", None)
        with self.assertRaisesRegex(frappe.ValidationError, self.standard.name):
            export.pohoda_xml(self.company, PERIOD)

    def test_company_without_ico(self):
        frappe.db.set_value("Company", self.company, "cz_ico", None)
        with self.assertRaisesRegex(frappe.ValidationError, "IČO"):
            export.pohoda_xml(self.company, PERIOD)

    def test_download_needs_an_accounts_role(self):
        for role, allowed in (("Accounts User", True), ("Sales User", False)):
            email = f"pohoda-{frappe.scrub(role)}-{self.tag.lower()}@example.com"
            user = frappe.get_doc({"doctype": "User", "email": email, "first_name": role, "send_welcome_email": 0})
            user.insert(ignore_permissions=True)
            user.add_roles(role)
            frappe.set_user(email)
            try:
                if allowed:
                    export.download(self.company, PERIOD)
                    self.assertEqual(frappe.response.type, "download")
                    self.assertTrue(frappe.response.filecontent.startswith(b"<?xml"))
                else:
                    with self.assertRaises(frappe.PermissionError):
                        export.download(self.company, PERIOD)
            finally:
                frappe.set_user("Administrator")
                frappe.local.response = frappe._dict()
