# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""The Czech tax invoice (with and without QR Platba) and quotation print formats render in Frappe's safe Jinja."""
import re

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe import _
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

    def print_html(self, invoice, reload=True):
        from frappe.www.printview import get_rendered_template

        html = get_rendered_template(frappe.get_doc("Sales Invoice", invoice.name) if reload else invoice,
                                     print_format=frappe.get_doc("Print Format", "Czech Tax Invoice"), no_letterhead=1)
        return " ".join(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<style>.*?</style>", "", html)).replace("&nbsp;", " ").split())

    def several_rates(self, sign=1, only=("Kurz", "Kniha", "Poukaz"), prices=None, **extra):
        vat = account(self.company, "343.200")
        items = []
        for name, price, tax in (("Kurz", 1210, {"tax_rate": 21}), ("Kniha", 1120, {"tax_rate": 12}), ("Poukaz", 500, {"not_applicable": 1})):
            if name not in only:
                continue
            title = f"{name} {self.company}"
            template = frappe.db.get_value("Item Tax Template", {"title": title}) or frappe.get_doc({
                "doctype": "Item Tax Template", "title": title, "company": self.company, "taxes": [{"tax_type": vat, **tax}]}).insert().name
            items.append({"item_name": name, "description": name, "qty": sign, "rate": (prices or {}).get(name, price), "uom": "Nos", "item_tax_template": template,
                          "income_account": account(self.company, "602")})
        taxes = [{"charge_type": "On Net Total", "account_head": vat, "rate": 21, "description": "DPH 21 % na výstupu", "included_in_print_rate": 1}]
        return sales_invoice(self.company, self.customer, "2026-12-18", 0, "Domestic", items=items, taxes=taxes, **{"disable_rounded_total": 1, **extra})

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

    def test_rounding_makes_the_total_add_up(self):
        def czk(value):
            return frappe.utils.fmt_money(value, currency="CZK")

        prices = {"Kurz": 1490, "Kniha": 449, "Poukaz": 500}
        invoice = self.several_rates(prices=prices)
        self.assertEqual((invoice.net_total, invoice.total_taxes_and_charges, invoice.grand_total), (2132.29, 306.7, 2439))
        credit = self.several_rates(-1, prices=prices, is_return=1, return_against=invoice.name)
        for document, sign in ((invoice, 1), (credit, -1)):
            self.assertIn(f"Celkem bez DPH {czk(sign * 2132.29)} DPH {czk(sign * 306.7)} Zaokrouhlení {czk(sign * 0.01)} ", self.print_html(document))
        # Rounded to whole crowns: one row with the haléř and the Rounding Adjustment together, or none when they cancel out.
        rounded = self.several_rates(prices={**prices, "Poukaz": 500.4}, disable_rounded_total=0)
        self.assertEqual((rounded.rounding_adjustment, rounded.rounded_total), (-0.4, 2439))
        text = self.print_html(rounded)
        self.assertIn(f"Zaokrouhlení {czk(-0.39)} ", text)
        self.assertEqual(text.count("Zaokrouhlení"), 1)
        rounded = self.several_rates(prices={**prices, "Poukaz": 500.01}, disable_rounded_total=0)
        self.assertEqual((rounded.rounding_adjustment, rounded.rounded_total), (-0.01, 2439))
        self.assertNotIn("Zaokrouhlení", self.print_html(rounded))
        self.assertNotIn("Zaokrouhlení", self.print_html(self.several_rates()))
        # A real mismatch is not rounding: it stays visible.
        invoice.reload()
        for difference, printed in ((0.05, True), (0.06, False), (-0.06, False), (1, False)):
            invoice.grand_total = 2438.99 + difference
            self.assertEqual("Zaokrouhlení" in self.print_html(invoice, reload=False), printed, difference)

    def test_layout_works_in_wkhtmltopdf(self):
        style = re.search(r"(?s)<style>(.*?)</style>", re.sub(r"(?s)/\*.*?\*/", "", self.render())).group(1)
        for unsupported in ("flex", "grid", "var("):
            self.assertNotIn(unsupported, style)

    def test_credit_note_says_what_it_corrects_and_why(self):
        invoice = sales_invoice(self.company, self.customer, "2026-12-18", 100, "Domestic")
        self.assertNotIn("Oprava dokladu", self.print_html(invoice))
        item = {"item_name": "Služba", "description": "Služba", "qty": -1, "rate": 100, "uom": "Nos", "income_account": account(self.company, "602")}
        credit = {"is_return": 1, "return_against": invoice.name, "items": [item]}
        text = self.print_html(sales_invoice(self.company, self.customer, "2026-12-19", 0, "Domestic", remarks="Vrácení <b>zboží</b>", **credit))
        for expected in ("Dobropis · opravný daňový doklad", f"Oprava dokladu č. {invoice.name}", "Důvod opravy: Vrácení", "Celkem s DPH"):
            self.assertIn(expected, text)
        self.assertNotIn("K úhradě", text)

    def test_credit_note_needs_a_reason(self):
        from czech_accounting.printing import correction_reason

        invoice = self.several_rates(remarks="Děkujeme za nákup")
        credit = {"is_return": 1, "return_against": invoice.name}
        # ERPNext fills empty Remarks with the order number, which is no reason; neither is the text of its older versions.
        for extra in ({}, {"remarks": " "}, {"remarks": "No Remarks"}, {"po_no": "OBJ-1"}, {"po_no": "OBJ-1", "po_date": "2026-12-01"}):
            with self.assertRaises(frappe.ValidationError) as error:
                self.several_rates(-1, **credit, **{"remarks": None, **extra})
            self.assertIn("Remarks", str(error.exception))
            frappe.clear_messages()
        # The way of the REST API: one POST of the document made by ERPNext, already submitted. A draft may still lack the reason.
        returned = make_sales_return(invoice.name)
        self.assertFalse(returned.remarks)
        payload = {**returned.as_dict(), "docstatus": 1}
        with self.assertRaises(frappe.ValidationError):
            frappe.get_doc(payload).insert()
        returned.insert()
        self.assertEqual(frappe.get_doc({**payload, "remarks": "Vrácení zboží"}).insert().docstatus, 1)
        for remarks in ("Vrácení zboží", "Against Customer Order OBJ-1: vráceno", "Against Customer Order OBJ-12"):
            self.assertEqual(correction_reason(frappe._dict(po_no="OBJ-1", po_date=None, remarks=remarks)), remarks)
        for lang, date in (("en", "01-12-2026"), ("cs", "01.12.2026")):
            remarks = " ".join((_("Against Customer Order {0}", lang).format("OBJ-1"), _("dated {0}", lang).format(date)))
            self.assertEqual(correction_reason(frappe._dict(po_no="OBJ-1", po_date="2026-12-01", remarks=remarks)), "")
        # A credit note submitted earlier without a reason can still be printed and cancelled.
        old = self.several_rates(-1, ("Kniha",), **credit)
        old.db_set("remarks", "Against Customer Order OBJ-1")
        old.db_set("po_no", "OBJ-1")
        self.assertNotIn("Důvod opravy", self.print_html(old))
        old.reload()
        old.cancel()

    def test_document_without_vat_is_no_tax_document(self):
        invoice = self.several_rates(only=("Poukaz",))
        credit = self.several_rates(-1, ("Poukaz",), is_return=1, return_against=invoice.name, remarks=None)
        out_of_scope = sales_invoice(self.company, self.customer, "2026-12-18", 500, "Out of scope")
        for document, title in ((invoice, "Faktura"), (credit, "Dobropis"), (out_of_scope, "Faktura")):
            text = self.print_html(document)
            self.assertIn(f"{title} {document.name}", text)
            for wrong in ("daňový doklad", "DPH", "Základ daně", "21 %", "zdanitelného"):
                self.assertNotIn(wrong, text.replace("\xa0", " "))
        self.assertIn("Faktura · daňový doklad", self.print_html(self.several_rates(only=("Kniha", "Poukaz"))))

    def test_required_particulars_with_czech_number_format(self):
        def address(title, city, **link):
            return frappe.get_doc({"doctype": "Address", "address_title": f"{title} {self.company}", "address_type": "Billing", "city": city,
                                   "address_line1": "Zkušební 1", "pincode": "110 00", "country": "Czech Republic", "links": [link],
                                   "is_your_company_address": int(link["link_doctype"] == "Company")}).insert().name

        buyer = customer(f"Odběratel {self.company}", tax_id="CZ12345679")
        frappe.db.set_value("Currency", "CZK", "symbol_on_right", 1)
        frappe.db.set_value("Company", self.company, "tax_id", "CZ25596641")
        self.addCleanup(frappe.clear_cache)
        self.addCleanup(setattr, frappe.local, "user_date_format", None)
        invoice = sales_invoice(self.company, buyer, "2026-12-18", 12345.6, "Domestic", disable_rounded_total=1,
                                company_address=address("Sídlo", "Brno", link_doctype="Company", link_name=self.company),
                                customer_address=address("Odběratel", "Plzeň", link_doctype="Customer", link_name=buyer))
        with self.change_settings("System Settings", {"number_format": "# ###,##", "date_format": "dd.mm.yyyy"}):
            frappe.clear_cache()
            frappe.local.user_date_format = None
            text = self.print_html(invoice).replace("\xa0", " ")
        self.assertRegex(text, rf"Dodavatel {self.company} Zkušební 1.* Brno.* DIČ CZ25596641 Odběratel {buyer} Zkušební 1.* Plzeň.* DIČ CZ12345679")
        for expected in ("Datum vystavení 18.12.2026", "Základ daně 12 345,60 Kč", "2 592,58 Kč", "K úhradě 14 938,18 Kč"):
            self.assertIn(expected, text)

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
