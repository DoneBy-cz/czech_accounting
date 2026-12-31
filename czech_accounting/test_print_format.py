# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""The Czech tax invoice (with and without QR Platba) and quotation print formats render in Frappe's safe Jinja."""
import re

import frappe
from frappe.tests import IntegrationTestCase

from czech_accounting.testing import account, customer, new_czech_company, sales_invoice

IBAN = "CZ6508000000192000145399"


class TestCzechTaxInvoicePrint(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = new_czech_company(frappe.generate_hash(length=6).upper())
        cls.customer = customer("Print Test Customer")

    def render(self, company=None):
        invoice = sales_invoice(company or self.company, self.customer, "2026-12-18", 10000, "Domestic", due_date="2026-12-31")
        # Only the print format body: the full print view needs built assets, which CI does not have.
        from frappe.www.printview import get_rendered_template

        return get_rendered_template(frappe.get_doc("Sales Invoice", invoice.name),
                                     print_format=frappe.get_doc("Print Format", "Czech Tax Invoice"), no_letterhead=1)

    def test_without_bank_account_there_is_no_qr(self):
        company = new_czech_company(frappe.generate_hash(length=6).upper())
        html = self.render(company)
        self.assertIn(company, html)
        # Neither payment details nor labels of empty fields: this customer has no IČO.
        for text in ("QR Platba", "IBAN", "IČO"):
            self.assertNotIn(text, html)

    def test_with_company_iban_there_is_qr(self):
        if not frappe.db.exists("Bank", "Print Test Bank"):
            frappe.get_doc({"doctype": "Bank", "bank_name": "Print Test Bank"}).insert()
        frappe.get_doc({"doctype": "Bank Account", "account_name": f"CZK {self.company}", "bank": "Print Test Bank", "company": self.company,
                        "is_company_account": 1, "is_default": 1, "account": account(self.company, "221001"),
                        "iban": IBAN}).insert()
        html = self.render()
        for text in ("QR Platba", "19-2000145399/0800", "CZ65 0800 0000 1920 0014 5399", "Variabilní symbol"):
            self.assertIn(text, html)
        self.assertRegex(html, r'src="data:image/(svg\+xml|png)')

    def print_html(self, invoice):
        from frappe.www.printview import get_rendered_template

        html = get_rendered_template(frappe.get_doc("Sales Invoice", invoice.name),
                                     print_format=frappe.get_doc("Print Format", "Czech Tax Invoice"), no_letterhead=1)
        return " ".join(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<style>.*?</style>", "", html)).replace("&nbsp;", " ").split())

    def several_rates(self, sign=1, only=("Kurz", "Kniha", "Poukaz"), **extra):
        vat = account(self.company, "343.200")
        items = []
        for name, price, tax in (("Kurz", 1210, {"tax_rate": 21}), ("Kniha", 1120, {"tax_rate": 12}), ("Poukaz", 500, {"not_applicable": 1})):
            if name not in only:
                continue
            title = f"{name} {self.company}"
            template = frappe.db.get_value("Item Tax Template", {"title": title}) or frappe.get_doc({
                "doctype": "Item Tax Template", "title": title, "company": self.company, "taxes": [{"tax_type": vat, **tax}]}).insert().name
            items.append({"item_name": name, "description": name, "qty": sign, "rate": price, "uom": "Nos", "item_tax_template": template,
                          "income_account": account(self.company, "602")})
        taxes = [{"charge_type": "On Net Total", "account_head": vat, "rate": 21, "description": "DPH 21 % na výstupu", "included_in_print_rate": 1}]
        return sales_invoice(self.company, self.customer, "2026-12-18", 0, "Domestic", items=items, taxes=taxes, disable_rounded_total=1, **extra)

    def test_vat_per_rate(self):
        def money(value):
            return frappe.utils.fmt_money(value, currency="CZK")

        invoice = self.several_rates()
        credit = self.several_rates(-1, is_return=1, return_against=invoice.name)
        for document, sign in ((invoice, 1), (credit, -1)):
            text = self.print_html(document)
            for line in (f"21 % {money(sign * 1000)} {money(sign * 210)}", f"12 % {money(sign * 1000)} {money(sign * 120)}",
                         f"Nepodléhá DPH {money(sign * 500)} –", f"Celkem bez DPH {money(sign * 2500)} DPH {money(sign * 330)}"):
                self.assertIn(line, text.replace("\xa0", " "))
        # A partial credit note of the 12 % item: the tax row still says 21 %.
        partial = self.print_html(self.several_rates(-1, ("Kniha",), is_return=1, return_against=invoice.name)).replace("\xa0", " ")
        self.assertIn(f"12 % {money(-1000)} {money(-120)}", partial)
        self.assertNotIn("21 %", partial)
        self.assertNotIn("Sazba DPH", self.print_html(sales_invoice(self.company, self.customer, "2026-12-18", 100, "Domestic")))

    def test_credit_note_says_what_it_corrects_and_why(self):
        invoice = sales_invoice(self.company, self.customer, "2026-12-18", 100, "Domestic")
        self.assertNotIn("Oprava dokladu", self.print_html(invoice))
        item = {"item_name": "Služba", "description": "Služba", "qty": -1, "rate": 100, "uom": "Nos", "income_account": account(self.company, "602")}
        credit = {"is_return": 1, "return_against": invoice.name, "items": [item]}
        text = self.print_html(sales_invoice(self.company, self.customer, "2026-12-19", 0, "Domestic", remarks="Vrácení <b>zboží</b>", **credit))
        for expected in ("Dobropis · opravný daňový doklad", f"Oprava dokladu č. {invoice.name}", "Důvod opravy: Vrácení", "Celkem s DPH"):
            self.assertIn(expected, text)
        self.assertNotIn("K úhradě", text)
        # ERPNext fills empty Remarks with the order number, which is no reason.
        ordered = sales_invoice(self.company, self.customer, "2026-12-19", 0, "Domestic", po_no="OBJ-1", **credit)
        self.assertIn("OBJ-1", ordered.remarks)
        self.assertNotIn("Důvod opravy", self.print_html(ordered))

    def test_amount_due_is_in_the_invoice_currency(self):
        from czech_accounting.qr_payment import invoice_amount_due

        # A new EUR draft: ERPNext has filled outstanding_amount in CZK.
        invoice = frappe._dict(docstatus=0, grand_total=100, outstanding_amount=2500, currency="EUR", party_account_currency="EUR")
        self.assertEqual(invoice_amount_due(invoice), 100)
        invoice.update(docstatus=1, outstanding_amount=40)
        self.assertEqual(invoice_amount_due(invoice), 40)
        invoice.party_account_currency = "CZK"
        self.assertEqual(invoice_amount_due(invoice), 100)

    def test_texts_and_colour_cannot_inject_markup(self):
        from czech_accounting.printing import print_accent_color

        invoice = sales_invoice(self.company, self.customer, "2026-12-18", 10000, "Domestic", due_date="2026-12-31")
        invoice.items[0].description = "&lt;script&gt;alert(1)&lt;/script&gt;"
        invoice.taxes[0].description = "&lt;img src=x onerror=alert(2)&gt;"
        from frappe.www.printview import get_rendered_template

        html = get_rendered_template(invoice, print_format=frappe.get_doc("Print Format", "Czech Tax Invoice"), no_letterhead=1)
        self.assertIn("alert(1)", html)
        self.assertNotIn("<script>alert(1)", html)
        self.assertNotIn("<img src=x", html)
        self.assertEqual(print_accent_color("#e6294a"), "#e6294a")
        self.assertEqual(print_accent_color("red; background: url(http://example.com)"), "#1d1d1b")

    def test_private_file_of_another_document_is_not_a_logo(self):
        from czech_accounting.printing import company_logo

        file = frappe.get_doc({"doctype": "File", "file_name": "private-logo.svg", "is_private": 1,
                               "content": "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1 1'/>"}).insert()
        frappe.db.set_value("Company", self.company, "company_logo", file.file_url)
        self.addCleanup(frappe.clear_document_cache, "Company", self.company)
        frappe.clear_document_cache("Company", self.company)
        self.assertEqual(company_logo(self.company), "")
        file.db_set({"attached_to_doctype": "Company", "attached_to_name": self.company})
        self.assertTrue(company_logo(self.company).startswith("data:image/svg+xml;base64,"))

    def test_quotation(self):
        from frappe.www.printview import get_rendered_template

        from czech_accounting.setup.vat_templates import sales_tax_rows

        quotation = frappe.get_doc({
            "doctype": "Quotation", "quotation_to": "Customer", "party_name": self.customer, "company": self.company,
            "transaction_date": "2026-12-18", "valid_till": "2026-12-31", "currency": "CZK", "conversion_rate": 1,
            "items": [{"item_name": "Montáž", "description": "Montáž", "qty": 2, "rate": 5000, "uom": "Nos"}],
            "taxes": sales_tax_rows(21, account(self.company, "343.200")), "terms": "Platba převodem do 14 dnů."}).insert()
        html = get_rendered_template(quotation, print_format=frappe.get_doc("Print Format", "Czech Quotation"), no_letterhead=1)
        for text in ("Cenová nabídka", "Montáž", frappe.utils.formatdate("2026-12-31"), "DPH 21 % na výstupu",
                     frappe.utils.fmt_money(12100, currency="CZK").replace(" ", "&nbsp;"), "Platba převodem do 14 dnů."):
            self.assertIn(text, html)
