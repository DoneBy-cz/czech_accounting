# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""EPO XML downloads from real ERPNext invoices: company header, control statement sections (credit note
in the section of its original), return totals equal to the report, access checks.

Expected values are written by hand; the company is new for every run, so the period totals are exact.
"""
import os
import random
import xml.etree.ElementTree as ET
from datetime import date

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import today

from czech_accounting.czech_accounting.report.radky_priznani_dph import radky_priznani_dph as report
from czech_accounting.testing import customer, new_czech_company, purchase_invoice, sales_invoice, supplier
from czech_accounting.vat import filing, return_lines

try:
    from lxml import etree as lxml_etree
except ImportError:
    lxml_etree = None

TESTDATA = os.path.join(os.path.dirname(__file__), "testdata")
PERIOD = "2026-11"


def tax_id() -> str:
    return f"CZ{random.randint(10**7, 10**8 - 1)}"


def records(xml: bytes, form: str) -> list[tuple[str, dict]]:
    return [(child.tag, dict(child.attrib)) for child in ET.fromstring(xml).find(form)]


class TestFiling(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tag = frappe.generate_hash(length=6).upper()
        cls.company = new_czech_company(cls.tag)
        cls.dic = tax_id()
        frappe.db.set_value("Company", cls.company, {
            "tax_id": cls.dic, "email": "ucetni@example.cz", "phone_no": "+420 222 333 444", "cz_tax_office": "451",
            "cz_tax_office_branch": "2001", "cz_nace": "620100", "cz_signatory_first_name": "Jana",
            "cz_signatory_last_name": "Nováková", "cz_signatory_position": "jednatelka"})
        address = frappe.get_doc({"doctype": "Address", "address_title": cls.company, "address_type": "Billing",
                                  "address_line1": "Na Florenci 2116/15", "city": "Praha", "pincode": "110 00",
                                  "country": "Czech Republic", "is_your_company_address": 1,
                                  "links": [{"link_doctype": "Company", "link_name": cls.company}]})
        address.insert(ignore_permissions=True)

        cls.customer_dic, cls.supplier_dic = tax_id(), tax_id()
        payer = customer(f"Odberatel CZ {cls.tag}", tax_id=cls.customer_dic)
        retail = customer(f"Maloodberatel {cls.tag}")
        cz = supplier(f"Dodavatel KH {cls.tag}", cls.supplier_dic)
        cls.big = sales_invoice(cls.company, payer, "2026-11-05", 20000, "Domestic")
        cls.small = sales_invoice(cls.company, retail, "2026-11-06", 2000, "Domestic")
        cls.bill_no = f"PF-{cls.tag}"
        cls.purchase = purchase_invoice(cls.company, cz, cls.bill_no, "2026-11-07", 30000, "Domestic", received="2026-11-08")

        from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

        credit_note = make_sales_return(cls.big.name)
        credit_note.posting_date = credit_note.due_date = credit_note.cz_duzp = "2026-11-20"
        credit_note.set_posting_time = 1
        credit_note.remarks = "Sleva z ceny"
        credit_note.items[0].qty, credit_note.items[0].rate = -1, 5000
        credit_note.insert()
        credit_note.submit()
        cls.credit_note = credit_note
        frappe.db.commit()  # noqa: shared by the tests; IntegrationTestCase rolls back per test

    def test_company_header(self):
        header = filing.company_header(self.company)
        self.assertEqual({k: header[k] for k in ("dic", "typ_ds", "street", "house_number", "orientation_number", "city",
                                                  "pincode", "country_name", "email", "tax_office")},
                         {"dic": self.dic, "typ_ds": "P", "street": "Na Florenci", "house_number": "2116",
                          "orientation_number": "15", "city": "Praha", "pincode": "110 00",
                          "country_name": "ČESKÁ REPUBLIKA", "email": "ucetni@example.cz", "tax_office": "451"})

    def test_control_statement(self):
        name, xml = filing.control_statement_xml(self.company, PERIOD)
        self.assertEqual(name, f"DPHKH1_{self.dic}_{PERIOD}.xml")
        rows = records(xml, "DPHKH1")
        by_tag = lambda tag: [attributes for t, attributes in rows if t == tag]  # noqa: E731
        dic = self.customer_dic[2:]
        self.assertEqual(by_tag("VetaA4"), [
            {"dic_odb": dic, "c_evid_dd": self.big.name, "dppd": "05.11.2026", "kod_rezim_pl": "0", "zdph_44": "N",
             "zakl_dane1": "20000.00", "dan1": "4200.00"},
            # 6 050 CZK incl. VAT, but its original is above the limit, so it stays in A.4.
            {"dic_odb": dic, "c_evid_dd": self.credit_note.name, "dppd": "20.11.2026", "kod_rezim_pl": "0", "zdph_44": "N",
             "zakl_dane1": "-5000.00", "dan1": "-1050.00"},
        ])
        self.assertEqual(by_tag("VetaA5"), [{"zakl_dane1": "2000.00", "dan1": "420.00"}])
        self.assertEqual(by_tag("VetaB2"), [
            {"dic_dod": self.supplier_dic[2:], "c_evid_dd": self.bill_no, "dppd": "07.11.2026", "pomer": "N", "zdph_44": "N",
             "zakl_dane1": "30000.00", "dan1": "6300.00"}])
        self.assertEqual(by_tag("VetaB3"), [])
        self.assertEqual(by_tag("VetaC"), [{"obrat23": "17000.00", "pln23": "30000.00"}])
        self.assertEqual(by_tag("VetaD")[0]["d_poddp"], date.fromisoformat(today()).strftime("%d.%m.%Y"))
        self.assertEqual(by_tag("VetaP")[0]["dic"], self.dic[2:])

    def test_vat_return_equals_report(self):
        name, xml = filing.vat_return_xml(self.company, PERIOD)
        self.assertEqual(name, f"DPHDP3_{self.dic}_{PERIOD}.xml")
        result = return_lines.build(report.documents(self.company, PERIOD))
        veta1 = dict(records(xml, "DPHDP3"))["Veta1"]
        self.assertEqual((veta1["obrat23"], veta1["dan23"]),
                         (str(result["lines"][1]["base_czk"]), str(result["lines"][1]["tax_czk"])))
        self.assertEqual((veta1["obrat23"], veta1["dan23"]), ("17000", "3570"))
        self.assertEqual(dict(records(xml, "DPHDP3"))["Veta4"], {"pln23": "30000", "odp_tuz23_nar": "6300",
                                                                 "odp_sum_nar": "6300"})

    def test_download_response(self):
        filing.download_control_statement(self.company, PERIOD)
        self.assertEqual((frappe.response.type, frappe.response.filename), ("download", f"DPHKH1_{self.dic}_{PERIOD}.xml"))
        self.assertTrue(frappe.response.filecontent.startswith(b"<?xml"))
        frappe.local.response = frappe._dict()

    def test_outputs_match_official_schemas(self):
        if lxml_etree is None:
            self.skipTest("lxml is not installed")
        for (_name, xml), schema in ((filing.vat_return_xml(self.company, PERIOD), "dphdp3_epo2.xsd"),
                                     (filing.control_statement_xml(self.company, PERIOD), "dphkh1_epo2.xsd")):
            validator = lxml_etree.XMLSchema(lxml_etree.parse(os.path.join(TESTDATA, schema)))
            document = lxml_etree.fromstring(xml)
            self.assertTrue(validator.validate(document), (schema, validator.error_log))

    def test_missing_header_data_is_listed(self):
        frappe.db.set_value("Company", self.company, {"cz_tax_office": "", "cz_signatory_position": ""})
        try:
            with self.assertRaises(frappe.ValidationError) as ctx:
                filing.vat_return_xml(self.company, PERIOD)
        finally:
            frappe.db.set_value("Company", self.company, {"cz_tax_office": "451", "cz_signatory_position": "jednatelka"})
        self.assertIn("Číslo finančního úřadu", str(ctx.exception))
        self.assertIn("Signatory position", str(ctx.exception))
        self.assertNotIn("DIČ", str(ctx.exception))

    def test_user_without_accounts_role_is_refused(self):
        email = f"bez-role-{self.tag.lower()}@example.com"
        if not frappe.db.exists("User", email):
            user = frappe.get_doc({"doctype": "User", "email": email, "first_name": "Bez role", "send_welcome_email": 0})
            user.insert(ignore_permissions=True)
            user.add_roles("Sales User")
        frappe.set_user(email)
        try:
            for function in (filing.download_vat_return, filing.download_control_statement):
                with self.assertRaises(frappe.PermissionError):
                    function(self.company, PERIOD)
        finally:
            frappe.set_user("Administrator")
