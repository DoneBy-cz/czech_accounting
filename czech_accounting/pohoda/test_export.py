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
from czech_accounting.testing import account, customer, new_czech_company, sales_invoice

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
        cls.credit_note.remarks = "Sleva"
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

    def test_every_problem_is_listed_and_the_rest_needs_a_confirmation(self):
        charge = sales_invoice(self.company, self.standard.customer, "2026-11-09", 500, "Reverse charge (§ 92)",
                               cz_reverse_charge_code="4")
        frappe.db.set_value("Sales Invoice Item", self.standard.items[0].name, "item_tax_rate", '{"343.200": 12}')
        frappe.db.set_value("Sales Invoice", self.foreign.name, "cz_vat_period", None)
        result = export.check(self.company, PERIOD)
        reasons = {row["invoice"]: row["reason"] for row in result["skipped"]}
        self.assertEqual(list(reasons), [self.standard.name, charge.name, self.foreign.name])
        for doc, reason in ((charge, "Reverse charge"), (self.standard, "different VAT rates"), (self.foreign, "no VAT period")):
            self.assertIn(reason, reasons[doc.name])
        self.assertEqual(result["count"], 2)

        # Without the confirmation, or with a confirmation of another list, there is no file.
        for confirmed in ((), (charge.name, self.standard.name)):
            with self.assertRaisesRegex(frappe.ValidationError, self.foreign.name):
                export.pohoda_xml(self.company, PERIOD, confirmed)
        xml = export.pohoda_xml(self.company, PERIOD, list(reasons))[1]
        self.assertEqual([item.get("id") for item in ET.fromstring(xml)], [self.reduced.name, self.credit_note.name])

    def test_nothing_to_confirm(self):
        self.assertEqual(export.check(self.company, PERIOD), {"count": 4, "skipped": [], "cancelled": []})

    def exported(self, doc):
        """The only document of September 2026: amounts of its lines, rounding mode and the rounding."""
        doc.reload()
        root = ET.fromstring(export.pohoda_xml(self.company, "2026-09")[1])
        self.assertEqual([item.get("id") for item in root], [doc.name])
        amounts = lambda tag: [e.text for e in root.iterfind(f".//typ:{tag}", NS)]  # noqa: E731
        return amounts("price"), amounts("priceVAT"), root.find(".//inv:roundingDocument", NS).text, amounts("priceRound")

    def september(self, amount, rate=21, **values):
        return sales_invoice(self.company, self.standard.customer, "2026-09-05", amount, "Domestic", rate=rate, **values)

    def test_haler_between_the_vat_and_the_total(self):
        # 107.55 - 10 % of the total: ERPNext posts 96.79 + 11.61 = 108.40, but its total is 108.41, rounded to 108.
        discount = {"apply_discount_on": "Grand Total", "additional_discount_percentage": 10}
        doc = self.september(107.55, 12, **discount)
        self.assertEqual((doc.net_total, doc.grand_total, doc.rounded_total), (96.79, 108.41, 108))
        self.assertEqual(self.exported(doc), (["96.79"], ["11.61"], "math2one", ["-0.40"]))

    def test_haler_without_rounding_to_koruna(self):
        doc = self.september(107.55, 12, apply_discount_on="Grand Total", additional_discount_percentage=10,
                             disable_rounded_total=1)
        self.assertEqual((doc.grand_total, doc.rounded_total), (108.41, 0))
        self.assertEqual(self.exported(doc), (["96.79", "0.01"], ["11.61", "0.00"], "none", ["0.00"]))

    def test_total_rounded_to_zero(self):
        doc = self.september(0.25)
        self.assertEqual((doc.grand_total, doc.rounded_total), (0.30, 0))
        self.assertEqual(self.exported(doc), (["0.25"], ["0.05"], "math2one", ["-0.30"]))

    def test_credit_note_with_half_a_koruna(self):
        from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

        original = sales_invoice(self.company, self.standard.customer, "2026-08-05", 99.59, "Domestic")
        note = make_sales_return(original.name)
        note.posting_date = note.due_date = note.cz_duzp = "2026-09-20"
        note.set_posting_time = 1
        note.remarks = "Vrácení zboží"
        note.insert()
        note.submit()
        self.assertEqual((note.grand_total, note.rounded_total), (-120.5, -120))
        self.assertEqual(self.exported(note), (["-99.59", "0.50"], ["-20.91", "0.00"], "none", ["0.00"]))

    def test_control_character_in_a_text(self):
        doc = self.september(100, submit=False)
        doc.items[0].item_name = "Kabel\x0b3 m"
        doc.save()
        doc.submit()
        self.assertEqual(self.exported(doc)[0], ["100.00"])

    def opening_balance(self, **values):
        doc = self.september(1000, submit=False, **values)
        doc.is_opening, doc.cz_vat_supply_type, doc.taxes = "Yes", "Out of scope", []
        doc.items[0].income_account = frappe.db.get_value("Account", {"company": self.company, "account_type": "Temporary"})\
            or account(self.company, "701")
        doc.save()
        doc.submit()
        doc.reload()
        self.assertEqual(doc.is_opening, "Yes")
        return doc

    def test_opening_balance_is_left_out_with_a_notice(self):
        doc = self.opening_balance()
        result = export.check(self.company, "2026-09")
        self.assertEqual((result["count"], [row["invoice"] for row in result["skipped"]]), (0, [doc.name]))
        self.assertIn("opening", result["skipped"][0]["reason"])
        with self.assertRaisesRegex(frappe.ValidationError, "no issued invoice"):
            export.pohoda_xml(self.company, "2026-09", [doc.name])

    def test_cancelled_and_amended_invoices_are_announced(self):
        first, only_cancelled = self.september(100), self.september(200)
        for doc in (first, only_cancelled):
            doc.reload()
            doc.cancel()
        amended = frappe.copy_doc(first)
        amended.amended_from, amended.docstatus = first.name, 0
        amended.insert()
        amended.submit()
        self.assertEqual(export.check(self.company, "2026-09"), {"count": 1, "skipped": [], "cancelled": [
            {"invoice": first.name, "replaced_by": amended.name}, {"invoice": only_cancelled.name, "replaced_by": None}]})

        # The replacement may be in another period than the cancelled invoice.
        frappe.db.set_value("Sales Invoice", first.name, "cz_vat_period", "2026-08")
        frappe.db.set_value("Sales Invoice", only_cancelled.name, "cz_vat_period", "2026-08")
        self.assertEqual(export.check(self.company, "2026-09")["cancelled"],
                         [{"invoice": first.name, "replaced_by": amended.name}])

    def test_whole_chain_of_amendments_is_announced(self):
        # A (July) -> B (August) -> C (September): Pohoda may have any of them, not only the last cancelled one.
        chain = [self.september(100)]
        for period in ("2026-07", "2026-08"):
            doc = chain[-1]
            doc.reload()
            doc.cancel()
            frappe.db.set_value("Sales Invoice", doc.name, "cz_vat_period", period)
            amended = frappe.copy_doc(doc)
            amended.amended_from, amended.docstatus, amended.cz_vat_period = doc.name, 0, None
            amended.insert()
            amended.submit()
            chain.append(amended)
        a, b, c = (doc.name for doc in chain)
        self.assertEqual(export.check(self.company, "2026-09"), {"count": 1, "skipped": [], "cancelled": [
            {"invoice": a, "replaced_by": c}, {"invoice": b, "replaced_by": c}]})

    def cancelled_in_august(self, doc):
        doc.reload()
        doc.cancel()
        frappe.db.set_value("Sales Invoice", doc.name, "cz_vat_period", "2026-08")
        return doc.name

    def test_replacement_that_cannot_be_exported(self):
        # Pohoda may have the August invoice; its replacement is entered there by hand and both would be booked.
        first = self.cancelled_in_august(self.september(100))
        amended = sales_invoice(self.company, self.standard.customer, "2026-09-06", 100, "Reverse charge (§ 92)",
                                cz_reverse_charge_code="4", amended_from=first)
        self.september(200)
        result = export.check(self.company, "2026-09")
        self.assertEqual((result["count"], [row["invoice"] for row in result["skipped"]]), (1, [amended.name]))
        self.assertEqual(result["cancelled"], [{"invoice": first, "replaced_by": amended.name}])
        with self.assertRaisesRegex(frappe.ValidationError, f"cancelled.*{first}"):
            export.pohoda_xml(self.company, "2026-09", [amended.name])
        self.assertTrue(export.pohoda_xml(self.company, "2026-09", [amended.name], [first])[1])

    def test_amended_opening_balance_is_not_announced(self):
        # Pohoda has the original invoice and no version of the opening balance, so there is nothing to correct in it.
        first = self.cancelled_in_august(self.opening_balance())
        amended = self.opening_balance(amended_from=first)
        result = export.check(self.company, "2026-09")
        self.assertEqual(([row["invoice"] for row in result["skipped"]], result["cancelled"]), ([amended.name], []))

    def test_invoice_cancelled_after_the_list_was_shown(self):
        doc = self.september(100)
        self.september(200)
        shown = export.check(self.company, "2026-09")
        self.assertEqual((shown["count"], shown["cancelled"]), (2, []))
        doc.reload()
        doc.cancel()
        for method in (export.verify, export.download):
            with self.assertRaisesRegex(frappe.ValidationError, doc.name):
                method(self.company, "2026-09", "[]", "[]")
        # Shown again and confirmed.
        self.assertEqual([row["invoice"] for row in export.check(self.company, "2026-09")["cancelled"]], [doc.name])
        self.assertTrue(export.pohoda_xml(self.company, "2026-09", [], [doc.name])[1])

    def test_invalid_confirmation(self):
        for value in (None, 5, "null", "5", "{}", "[1]", "not json"):
            with self.subTest(value), self.assertRaisesRegex(frappe.ValidationError, "list of invoice numbers"):
                export.download(self.company, PERIOD, value)

    def test_invoice_without_period_of_another_customer_is_not_disclosed(self):
        # The user may read the only invoice with a VAT period, but not the one without it.
        own = self.september(100)
        other = sales_invoice(self.company, customer(f"Cizí odběratel {self.tag}"), "2026-09-06", 100, "Domestic")
        frappe.db.set_value("Sales Invoice", other.name, "cz_vat_period", None)
        email = f"pohoda-restricted-{self.tag.lower()}@example.com"
        user = frappe.get_doc({"doctype": "User", "email": email, "first_name": "Restricted", "send_welcome_email": 0})
        user.insert(ignore_permissions=True)
        user.add_roles("Accounts User")
        frappe.permissions.add_user_permission("Customer", own.customer, email, ignore_permissions=True)
        frappe.set_user(email)
        try:
            for method in (export.check, export.verify, export.download):
                with self.assertRaises(frappe.PermissionError) as ctx:
                    method(self.company, "2026-09")
                self.assertNotIn(other.name, str(ctx.exception))
        finally:
            frappe.set_user("Administrator")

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
                    self.assertEqual(export.check(self.company, PERIOD)["count"], 4)
                    export.download(self.company, PERIOD, "[]")
                    self.assertEqual(frappe.response.type, "download")
                    self.assertTrue(frappe.response.filecontent.startswith(b"<?xml"))
                else:
                    for method in (export.check, export.verify, export.download):
                        with self.assertRaises(frappe.PermissionError):
                            method(self.company, PERIOD)
            finally:
                frappe.set_user("Administrator")
                frappe.local.response = frappe._dict()
