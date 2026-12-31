# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Czech VAT on real ERPNext invoices: ledger entries, VAT period and return lines per supply type.

Expected values are written by hand from the VAT Act and the reference examples, not computed by the
code under test. Every run uses its own company (period totals stay exact) and unique numbers.
"""
import json
import re
from decimal import Decimal as D

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.tests import IntegrationTestCase

from czech_accounting.testing import (
    account,
    amounts,
    customer,
    gl,
    new_czech_company,
    purchase_invoice,
    sales_invoice,
    supplier,
)
from czech_accounting.czech_accounting.report.radky_priznani_dph import radky_priznani_dph as report
from czech_accounting.vat import return_lines


def lines_of(company, invoice):
    return {n: (v["base"], v["tax"]) for n, v in return_lines.build(report.documents(company, invoice=invoice))["lines"].items()}


def period_lines(company, period):
    result = return_lines.build(report.documents(company, period))
    return {n: (v["base"], v["tax"]) for n, v in result["lines"].items()}, result["totals"]


def exchange_rate(date, currency, rate):
    # Stored so the test never depends on an online rate service (which returns 0 when unreachable).
    if not frappe.db.exists("Currency Exchange", {"from_currency": currency, "to_currency": "CZK", "date": date}):
        frappe.get_doc({"doctype": "Currency Exchange", "date": date, "from_currency": currency, "to_currency": "CZK",
                        "exchange_rate": rate, "for_buying": 1, "for_selling": 1}).insert(ignore_permissions=True)


class CzechVATTestCase(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tag = frappe.generate_hash(length=6).upper()
        cls.company = new_czech_company(cls.tag)
        from czech_accounting.setup.coa import set_company_defaults

        set_company_defaults(cls.company, "exchange_gain_loss_account:563,default_advance_paid_account:314,"
                                          "book_advance_payments_in_separate_party_account:1")
        cls.cz = supplier(f"Dodavatel CZ {cls.tag}", f"CZ1{cls.tag}")

    def no(self, suffix):
        return f"{self.tag}-{suffix}"

    def assertRejected(self, function, fragment):
        frappe.db.savepoint("rejected")
        try:
            with self.assertRaises(frappe.ValidationError) as ctx:
                function()
            self.assertIn(fragment.lower(), str(ctx.exception).lower())
        finally:
            frappe.db.rollback(save_point="rejected")


class TestPurchaseInvoices(CzechVATTestCase):
    def test_p1_domestic_21(self):
        p1 = purchase_invoice(self.company, self.cz, self.no("T1"), "2026-10-05", 10000, "Domestic", received="2026-10-05")
        self.assertEqual(gl("Purchase Invoice", p1.name), amounts({"518": (10000, 0), "343.100": (2100, 0), "321": (0, 12100)}))
        self.assertEqual((p1.cz_vat_period, lines_of(self.company, p1.name)), ("2026-10", {40: (D(10000), D(2100))}))

    def test_p1c_non_payer_has_no_vat_and_no_line(self):
        non_payer = supplier(f"Jan Novák grafika {self.tag}")
        p = purchase_invoice(self.company, non_payer, self.no("T1c"), "2026-10-12", 4000, "Out of scope")
        self.assertEqual((gl("Purchase Invoice", p.name), lines_of(self.company, p.name)),
                         (amounts({"518": (4000, 0), "321": (0, 4000)}), {}))

    def test_p1d_duzp_september_received_october(self):
        p = purchase_invoice(self.company, self.cz, self.no("T1d"), "2026-09-30", 2000, "Domestic", received="2026-10-03")
        self.assertEqual((str(p.posting_date), p.cz_vat_period), ("2026-09-30", "2026-10"))
        self.assertRejected(lambda: purchase_invoice(self.company, self.cz, self.no("T1d2"), "2026-09-30", 2000, "Domestic",
                                                     received="2026-10-03", period="2026-09", submit=False), "earlier")

    def test_p2_eu_service_in_eur_and_payment_with_exchange_loss(self):
        eu = supplier(f"EU Services {self.tag}", f"IE{self.tag}X", "EUR", self.company)
        p2 = purchase_invoice(self.company, eu, self.no("T2"), "2026-10-06", 100, "EU service (§ 9/1)", currency="EUR",
                              conversion_rate=24.30)
        self.assertEqual(gl("Purchase Invoice", p2.name),
                         amounts({"518": (2430, 0), "343.100": (D("510.30"), 0), "343.200": (0, D("510.30")), "321.EUR": (0, 2430)}))
        self.assertEqual(lines_of(self.company, p2.name), {5: (D(2430), D("510.30")), 43: (D(2430), D("510.30"))})
        # P6a: paid from the CZK account at 24.50, an exchange loss of 20 CZK.
        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

        exchange_rate("2026-10-15", "EUR", 24.5)
        pe = get_payment_entry("Purchase Invoice", p2.name, bank_account=account(self.company, "221001"))
        pe.posting_date, pe.reference_no, pe.reference_date = "2026-10-15", self.no("PAY"), "2026-10-15"
        pe.paid_amount, pe.source_exchange_rate = 2450, 1
        pe.received_amount, pe.target_exchange_rate = 100, 24.5
        pe.references[0].allocated_amount = 100
        pe.insert()
        pe.submit()
        loss = sum(D(str(x.debit)) - D(str(x.credit)) for x in frappe.get_all(
            # ERPNext 16 books the difference in its own exchange gain/loss journal, so read the account, not the payment.
            "GL Entry", filters={"account": account(self.company, "563"), "is_cancelled": 0},
            fields=["debit", "credit"]))
        self.assertEqual((loss, D(str(p2.reload().outstanding_amount))), (D(20), D(0)))

    def test_p3_third_country_service_in_usd(self):
        us = supplier(f"US Software {self.tag}", None, "USD", self.company)
        p3 = purchase_invoice(self.company, us, self.no("T3"), "2026-10-07", 50, "Third-country service (§ 9/1)", currency="USD",
                              conversion_rate=21)
        self.assertEqual(gl("Purchase Invoice", p3.name),
                         amounts({"518": (1050, 0), "343.100": (D("220.50"), 0), "343.200": (0, D("220.50")), "321.USD": (0, 1050)}))
        self.assertEqual(lines_of(self.company, p3.name), {12: (D(1050), D("220.50")), 43: (D(1050), D("220.50"))})

    def test_p4_reverse_charge(self):
        st = supplier(f"Stavby CZ {self.tag}", f"CZ2{self.tag}")
        p4 = purchase_invoice(self.company, st, self.no("T4"), "2026-10-08", 20000, "Reverse charge (§ 92)")
        self.assertEqual(gl("Purchase Invoice", p4.name),
                         amounts({"518": (20000, 0), "343.100": (4200, 0), "343.200": (0, 4200), "321": (0, 20000)}))
        self.assertEqual(lines_of(self.company, p4.name), {10: (D(20000), D(4200)), 43: (D(20000), D(4200))})

    def test_p5a_advance_and_final_invoice(self):
        adv = supplier(f"Zalohovy dodavatel {self.tag}", f"CZ3{self.tag}")
        pe = frappe.get_doc({
            "doctype": "Payment Entry", "company": self.company, "payment_type": "Pay", "party_type": "Supplier", "party": adv,
            "posting_date": "2026-10-02", "paid_from": account(self.company, "221001"), "paid_to": account(self.company, "314"),
            "paid_amount": 6050, "received_amount": 6050, "reference_no": self.no("ADV"), "reference_date": "2026-10-02"})
        pe.insert()
        pe.submit()
        self.assertEqual(gl("Payment Entry", pe.name), amounts({"314": (6050, 0), "221001": (0, 6050)}))
        p5 = purchase_invoice(self.company, adv, self.no("T5"), "2026-10-20", 5000, "Domestic", received="2026-10-20", submit=False,
                              allocate_advances_automatically=1)
        p5.set_advances()
        p5.save()
        p5.submit()
        self.assertEqual(gl("Purchase Invoice", p5.name), amounts({"518": (5000, 0), "343.100": (1050, 0), "321": (0, 6050)}))
        self.assertEqual((lines_of(self.company, p5.name), D(str(p5.reload().outstanding_amount))), ({40: (D(5000), D(1050))}, D(0)))

    def test_p7_debit_note(self):
        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

        p1 = purchase_invoice(self.company, self.cz, self.no("T7"), "2026-10-05", 10000, "Domestic", received="2026-10-05")
        note = make_debit_note(p1.name)
        note.bill_no, note.bill_date, note.posting_date, note.set_posting_time = self.no("T7-DN"), "2026-10-25", "2026-10-25", 1
        note.cz_date_received, note.cz_duzp, note.cz_vat_period = "2026-10-25", "2026-10-25", ""
        note.items[0].rate = 2000
        note.insert()
        note.submit()
        self.assertEqual(gl("Purchase Invoice", note.name), amounts({"518": (0, 2000), "343.100": (0, 420), "321": (2420, 0)}))
        self.assertEqual(lines_of(self.company, note.name), {40: (D(-2000), D(-420))})

    def test_p8_receipt_paid_by_card(self):
        card = supplier(f"Dodavatel uctenka {self.tag}", f"CZ4{self.tag}")
        p8 = purchase_invoice(self.company, card, self.no("T8"), "2026-10-09", D("826.45"), "Domestic", received="2026-10-09",
                              is_paid=1, cash_bank_account=account(self.company, "261"), paid_amount=1000)
        self.assertEqual(gl("Purchase Invoice", p8.name),
                         amounts({"518": (D("826.45"), 0), "343.100": (D("173.55"), 0), "321": (1000, 1000), "261": (0, 1000)}))
        self.assertEqual(lines_of(self.company, p8.name), {40: (D("826.45"), D("173.55"))})

    def test_invalid_inputs(self):
        self.assertRejected(lambda: purchase_invoice(self.company, self.cz, self.no("X1"), "2026-10-10", 100, None), "supply type")
        self.assertRejected(lambda: purchase_invoice(self.company, self.cz, self.no("X2"), "2026-10-10", 100, "Domestic", rate=15,
                                                     received="2026-10-10"), "rate")
        self.assertRejected(lambda: purchase_invoice(self.company, self.cz, self.no("X3"), "2026-10-10", 100, "EU supply",
                                                     submit=False), "cannot be used")

    def test_discount_on_grand_total_matches_ledger(self):
        p = purchase_invoice(self.company, self.cz, self.no("S1"), "2026-10-05", 10000, "Domestic", received="2026-10-05",
                             discount_amount=1000, apply_discount_on="Grand Total")
        self.assertEqual(gl("Purchase Invoice", p.name),
                         amounts({"518": (D("9173.55"), 0), "343.100": (D("1926.45"), 0), "321": (0, 11100)}))
        self.assertEqual(lines_of(self.company, p.name), {40: (D("9173.55"), D("1926.45"))})
        p2 = purchase_invoice(self.company, self.cz, self.no("S2"), "2026-10-05", 10000, "Domestic", received="2026-10-05",
                              discount_amount=1000, apply_discount_on="Net Total")
        self.assertEqual(lines_of(self.company, p2.name), {40: (D(9000), D(1890))})

    def test_manual_variable_symbol_is_normalised(self):
        p = purchase_invoice(self.company, self.cz, self.no("S3"), "2026-10-05", 100, "Domestic", received="2026-10-05",
                             cz_variable_symbol="0042", submit=False)
        self.assertEqual(p.cz_variable_symbol, "42")

    def test_tax_overrides_are_rejected(self):
        input_vat = account(self.company, "343.100")

        def item_template_12(doc):
            t = frappe.get_doc({"doctype": "Item Tax Template", "title": f"{self.tag} 12", "company": self.company,
                                "taxes": [{"tax_type": input_vat, "tax_rate": 12}]}).insert(ignore_permissions=True)
            doc.items[0].item_tax_template = t.name

        self.assertRejected(lambda: purchase_invoice(self.company, self.cz, self.no("S4"), "2026-10-05", 100, "Domestic",
                                                     received="2026-10-05", submit=False, edit=item_template_12), "overrides")
        actual_row = {"charge_type": "Actual", "account_head": input_vat, "tax_amount": 21, "description": "DPH", "category": "Total",
                      "add_deduct_tax": "Add"}
        self.assertRejected(lambda: purchase_invoice(self.company, self.cz, self.no("S5"), "2026-10-05", 100, "Domestic",
                                                     received="2026-10-05", submit=False,
                                                     edit=lambda d: d.append("taxes", actual_row)), "do not match")
        valuation_row = {"charge_type": "On Net Total", "account_head": input_vat, "rate": 21, "description": "DPH",
                         "category": "Valuation", "add_deduct_tax": "Add"}
        self.assertRejected(lambda: purchase_invoice(self.company, self.cz, self.no("S7"), "2026-10-05", 100, "Domestic",
                                                     received="2026-10-05", submit=False,
                                                     edit=lambda d: d.append("taxes", valuation_row)), "do not match")

    def test_existing_czech_template_is_accepted(self):
        template = frappe.db.get_value("Purchase Taxes and Charges Template",
                                       {"company": self.company, "title": ["like", "PDP 21 %%"]}, "name")
        from erpnext.controllers.accounts_controller import get_taxes_and_charges

        rows = get_taxes_and_charges("Purchase Taxes and Charges Template", template)
        p = purchase_invoice(self.company, self.cz, self.no("TPL"), "2026-10-08", 1000, "Reverse charge (§ 92)",
                             edit=lambda d: [d.append("taxes", r) for r in rows])
        self.assertEqual(gl("Purchase Invoice", p.name), amounts({"518": (1000, 0), "343.100": (210, 0), "343.200": (0, 210),
                                                                  "321": (0, 1000)}))


class TestSalesWithSeveralRates(CzechVATTestCase):
    """Items with their own rate (Item Tax Template) on one invoice: a course at 21 %, a book at 12 % and a gift voucher,
    which is not subject to VAT (§ 15b of the VAT Act)."""

    ROWS = (("Kurz", 1, 1210, 21), ("Kniha", 1, 1120, 12), ("Poukaz", 1, 500, "N/A"))

    def item_tax(self, rate, number="343.200"):
        title = f"DPH {rate} {number} {self.tag}"
        name = frappe.db.get_value("Item Tax Template", {"title": title, "company": self.company}, "name")
        tax = {"not_applicable": 1} if rate == "N/A" else {"tax_rate": rate}
        return name or frappe.get_doc({"doctype": "Item Tax Template", "title": title, "company": self.company, "taxes": [
            {"tax_type": account(self.company, number), **tax}]}).insert(ignore_permissions=True).name

    def shop_invoice(self, rows=ROWS, supply_type="Domestic", included=1, tax_id=None, date="2026-11-10", **extra):
        """``rows``: (name, quantity, price, rate); without a rate the item has no template."""
        taxes = [{"charge_type": "On Net Total", "account_head": account(self.company, "343.200"), "rate": 21, "description": "DPH",
                  "included_in_print_rate": included}] if supply_type == "Domestic" else []
        items = [{"item_name": name, "description": name, "qty": qty, "rate": price, "uom": "Nos",
                  "income_account": account(self.company, "602"), "item_tax_template": self.item_tax(rate) if rate is not None else None}
                 for name, qty, price, rate in rows]
        return sales_invoice(self.company, customer(f"Zákazník {tax_id or ''} {self.tag}", tax_id=tax_id), date, 0, supply_type,
                             **{"disable_rounded_total": 1, "taxes": taxes, "items": items, **extra})

    def test_prices_with_vat_and_credit_notes(self):
        invoice = self.shop_invoice()
        self.assertEqual(gl("Sales Invoice", invoice.name), amounts({"311": (2830, 0), "602": (0, 2500), "343.200": (0, 330)}))
        self.assertEqual(lines_of(self.company, invoice.name), {1: (D(1000), D(210)), 2: (D(1000), D(120))})
        full = make_sales_return(invoice.name)
        full.remarks = "Vrácení zboží"
        full.update({"posting_date": "2026-11-12", "set_posting_time": 1, "cz_duzp": "2026-11-12"})
        full.submit()
        self.assertEqual(lines_of(self.company, full.name), {1: (D(-1000), D(-210)), 2: (D(-1000), D(-120))})
        partial = self.shop_invoice([("Kniha", -1, 560, 12)], is_return=1, return_against=self.shop_invoice().name)
        self.assertEqual(lines_of(self.company, partial.name), {2: (D(-500), D(-60))})

    def test_item_without_its_own_rate_has_the_rate_of_the_invoice(self):
        invoice = self.shop_invoice([("Kurz", 1, 1000, None), ("Kniha", 1, 1000, 12)], included=0)
        self.assertEqual(lines_of(self.company, invoice.name), {1: (D(1000), D(210)), 2: (D(1000), D(120))})

    def test_discounts(self):
        on_total = self.shop_invoice(discount_amount=283, apply_discount_on="Grand Total")
        self.assertEqual(lines_of(self.company, on_total.name), {1: (D(900), D(189)), 2: (D(900), D(108))})
        on_net = self.shop_invoice(included=0, discount_amount=283, apply_discount_on="Net Total")
        self.assertEqual(lines_of(self.company, on_net.name), {1: (D(1089), D("228.69")), 2: (D(1008), D("120.96"))})
        invoice = self.shop_invoice()
        items = [d.as_dict(no_default_fields=True) for d in invoice.items]
        items[0].update(price_list_rate=1210, discount_percentage=50, rate=605)
        on_row = self.shop_invoice(items=items)
        self.assertEqual(lines_of(self.company, on_row.name), {1: (D(500), D(105)), 2: (D(1000), D(120))})

    def test_hellers_match_the_ledger(self):
        rows = [("A", 3, D("33.33"), 21), ("B", 7, D("19.99"), 12), ("C", 1, D("0.05"), 12), ("D", 1, D("100.01"), 21), ("E", 2, D("49.95"), "N/A")]
        invoice = self.shop_invoice(rows, discount_amount=33.37, apply_discount_on="Grand Total")
        lines, ledger = lines_of(self.company, invoice.name), gl("Sales Invoice", invoice.name)
        self.assertEqual(sum(tax for _, tax in lines.values()), ledger["343.200"][1])
        voucher = sum(D(str(i.base_net_amount)) for i in invoice.items if i.item_name == "E")
        self.assertEqual(sum(base for base, _ in lines.values()) + voucher, ledger["602"][1])
        for line, rate in ((1, D("0.21")), (2, D("0.12"))):
            self.assertLessEqual(abs(lines[line][0] * rate - lines[line][1]), D("0.01"))

    def test_foreign_currency_is_reported_in_czk(self):
        buyer = customer(f"EUR {self.tag}", "EUR", self.company)
        rows = [{"item_name": n, "description": n, "qty": 1, "rate": p, "uom": "Nos", "income_account": account(self.company, "602"),
                 "item_tax_template": self.item_tax(r)} for n, p, r in (("Kurz", 121, 21), ("Kniha", 112, 12), ("Poukaz", 50, "N/A"))]
        taxes = [{"charge_type": "On Net Total", "account_head": account(self.company, "343.200"), "rate": 21, "description": "DPH",
                  "included_in_print_rate": 1}]
        invoice = sales_invoice(self.company, buyer, "2026-11-10", 0, "Domestic", currency="EUR", conversion_rate=25, items=rows,
                                taxes=taxes)
        self.assertEqual(lines_of(self.company, invoice.name), {1: (D(2500), D(525)), 2: (D(2500), D(300))})

    def test_control_statement(self):
        from czech_accounting.vat import epo, filing

        def sections():
            return epo.classify_control_statement(filing.control_statement_documents(self.company, "2026-12"))

        both = {"zakl_dane1": D(1000), "dan1": D(210), "zakl_dane2": D(1000), "dan2": D(120)}
        self.shop_invoice(date="2026-12-10")
        self.assertEqual(({k: v for k, v in sections()["A5"].items() if v}, sections()["A4"]), (both, []))
        # The 10 000 CZK limit counts the whole document, also what is not subject to VAT; only the taxed part is reported.
        payer = {"tax_id": "CZ12345678", "date": "2026-12-11"}
        invoice = self.shop_invoice([*self.ROWS[:2], ("Poukaz", 1, 9000, "N/A")], **payer)
        self.shop_invoice([("Kniha", -1, 560, 12)], is_return=1, return_against=invoice.name, **payer)
        full, = sections()["A4"]
        self.assertEqual({k: full.get(k) for k in both}, both)
        # The credit note is below the limit by itself, so it is only in the sums with the first invoice.
        self.assertEqual({k: v for k, v in sections()["A5"].items() if v}, {**both, "zakl_dane2": D(500), "dan2": D(60)})

    def test_voucher_alone_is_out_of_scope(self):
        for rate in ("N/A", 0):
            invoice = self.shop_invoice([("Poukaz", 1, 500, rate)], "Out of scope")
            self.assertEqual((gl("Sales Invoice", invoice.name), lines_of(self.company, invoice.name)),
                             (amounts({"311": (500, 0), "602": (0, 500)}), {}))

    def test_wrong_rates_are_refused(self):
        for rate, message in ((0, "has 0 % VAT"), (15, "is not valid"), (12.5, "is not valid")):
            self.assertRejected(lambda: self.shop_invoice([("Kurz", 1, 1210, 21), ("X", 1, 100, rate)]), message)
        self.assertRejected(lambda: self.shop_invoice([("Kurz", 1, 1000, 21)], "Out of scope"), "has no VAT")
        self.assertRejected(lambda: self.shop_invoice([("Kurz", 1, 1000, 0)], "Export (third country)"), "overrides the VAT rate")
        item = {"item_name": "X", "description": "X", "qty": 1, "rate": 100, "uom": "Nos", "income_account": account(self.company, "602"),
                "item_tax_template": self.item_tax(12, "343.100")}
        self.assertRejected(lambda: self.shop_invoice(items=[item]), "only the output VAT account")

    def vat_row(self, rate=21, number="343.200", **extra):
        return {"charge_type": "On Net Total", "account_head": account(self.company, number), "rate": rate, "description": "DPH",
                "included_in_print_rate": 1, **extra}

    def test_tax_rows_that_lose_the_tax_of_an_item_are_refused(self):
        # The ledger would get 330 CZK of VAT and the return nothing: ERPNext keeps no tax per item for such a row.
        for extra in ({}, {"tax_amount": 330}):
            taxes = [self.vat_row(dont_recompute_tax=1, **extra)]
            self.assertRejected(lambda: self.shop_invoice(taxes=taxes), "must be calculated")
        # The zero of the second row would win for the items without a template: a course sold without VAT.
        rows = [("Kurz", 1, 1210, None), ("Poukaz", 1, 500, "N/A")]
        for items in (rows, rows[:1]):
            self.assertRejected(lambda: self.shop_invoice(items, taxes=[self.vat_row(), self.vat_row(0)]), "more than one tax row")
        row = {"category": "Total", "add_deduct_tax": "Add", "included_in_print_rate": 0}
        self.assertRejected(lambda: purchase_invoice(
            self.company, self.cz, self.no("Z1"), "2026-11-05", 100, "Domestic", received="2026-11-05",
            taxes=[self.vat_row(number="343.100", **row), self.vat_row(0, "343.100", **row)]), "more than one tax row")

    def test_missing_tax_detail_stops_the_return(self):
        for missing in ({}, {"rate": 12}):
            invoice = self.shop_invoice()
            frappe.db.delete("Item Wise Tax Detail", {"parent": invoice.name, **missing})
            self.assertRejected(lambda: report.documents(self.company, invoice=invoice.name), invoice.name)
        # The sum alone does not tell: the item of 0.01 CZK has no VAT.
        invoice = self.shop_invoice([("Kurz", 1, 1210, 21), ("Drobnost", 1, D("0.01"), 12)])
        frappe.db.delete("Item Wise Tax Detail", {"parent": invoice.name, "rate": 12})
        self.assertRejected(lambda: report.documents(self.company, invoice=invoice.name), invoice.name)
        invoice = self.shop_invoice()
        frappe.db.set_value("Item Wise Tax Detail", {"parent": invoice.name, "rate": 12}, "amount", 119)
        self.assertRejected(lambda: report.documents(self.company, invoice=invoice.name), invoice.name)
        # Older documents with one rate and no detail are reported from the document.
        invoice = self.shop_invoice([("Kurz", 1, 1210, None)])
        frappe.db.delete("Item Wise Tax Detail", {"parent": invoice.name})
        self.assertEqual(lines_of(self.company, invoice.name), {1: (D(1000), D(210))})

    def test_free_item_does_not_stop_the_return(self):
        for included in (1, 0):
            invoice = self.shop_invoice([("Kurz", 1, 1210, 21), ("Dárek", 1, 0, 12), ("Vzorek", 1, 0, None)], included=included)
            base = D(1000) if included else D(1210)
            self.assertEqual(lines_of(self.company, invoice.name)[1], (base, base * 21 / 100))

    def test_price_reduction_in_a_credit_note(self):
        credit = {"is_return": 1, "return_against": self.shop_invoice().name}
        # ERPNext credits a row with quantity 0, but does not take the VAT out of its price: 112 + 13.44 instead of 100 + 12.
        self.assertRejected(lambda: self.shop_invoice([("Kniha", 0, 112, 12)], **credit), "quantity 0")
        reduction = self.shop_invoice([("Kniha", -1, 112, 12)], **credit)
        self.assertEqual(lines_of(self.company, reduction.name), {2: (D(-100), D(-12))})
        net = self.shop_invoice([("Kniha", 0, 100, 12)], included=0, **credit)
        self.assertEqual(lines_of(self.company, net.name), {2: (D(-100), D(-12))})

    def test_credit_note_has_the_rate_of_the_credited_item(self):
        invoice = self.shop_invoice()
        for rate in (21, "N/A", None):
            credit = make_sales_return(invoice.name)
            credit.items = credit.items[1:2]
            credit.items[0].item_tax_template, credit.items[0].item_tax_rate = self.item_tax(rate) if rate else None, None
            self.assertRejected(credit.insert, "original invoice")
        # Without a link to the original row (as an external system may send it), the rate must be on the original invoice.
        book = {"is_return": 1, "return_against": self.shop_invoice([("Kniha", 1, 1120, 12)]).name}
        self.assertRejected(lambda: self.shop_invoice([("Kniha", -1, 1120, 21)], **book), "original invoice")
        self.assertEqual(lines_of(self.company, self.shop_invoice([("Kniha", -1, 1120, 12)], **book).name), {2: (D(-1000), D(-120))})

    def test_invoice_with_a_discount_credited_in_parts_leaves_nothing(self):
        invoice = self.shop_invoice([(name, 2, price, rate) for name, _, price, rate in self.ROWS],
                                    additional_discount_percentage=10, apply_discount_on="Grand Total")
        left = lines_of(self.company, invoice.name)
        self.assertEqual(left, {1: (D(1800), D(378)), 2: (D(1800), D(216))})
        for _ in range(2):
            credit = make_sales_return(invoice.name)
            credit.remarks = "Vrácení zboží"
            for item in credit.items:
                item.qty = item.stock_qty = -1
            credit.submit()
            part = lines_of(self.company, credit.name)
            left = {n: (base + part[n][0], tax + part[n][1]) for n, (base, tax) in left.items()}
        self.assertEqual(left, {1: (D(0), D(0)), 2: (D(0), D(0))})

    def test_received_invoice_still_has_one_rate_and_prices_without_vat(self):
        def included(doc):
            doc.append("taxes", {"charge_type": "On Net Total", "account_head": account(self.company, "343.100"), "rate": 21,
                                 "description": "DPH", "category": "Total", "add_deduct_tax": "Add", "included_in_print_rate": 1})

        def not_applicable(doc):
            doc.items[0].item_tax_template = self.item_tax("N/A", "343.100")

        for suffix, edit, message in (("I1", included, "do not match"), ("I2", not_applicable, "overrides the VAT rate")):
            self.assertRejected(lambda: purchase_invoice(self.company, self.cz, self.no(suffix), "2026-11-05", 100, "Domestic",
                                                         received="2026-11-05", edit=edit), message)

    def test_documents_with_one_rate_are_reported_as_before(self):
        buyer = customer(f"Jedna sazba {self.tag}")
        invoice = sales_invoice(self.company, buyer, "2026-08-05", D("999.99"), "Domestic")
        sales_invoice(self.company, buyer, "2026-08-06", D("333.33"), "Domestic", rate=12, discount_amount=10, apply_discount_on="Grand Total")
        sales_invoice(self.company, buyer, "2026-08-07", 700, "Export (third country)")
        sales_invoice(self.company, buyer, "2026-08-08", 800, "Out of scope")
        sales_invoice(self.company, buyer, "2026-08-09", 900, "Exempt without credit (§ 51)")
        sales_invoice(self.company, buyer, "2026-08-10", 0, "Domestic", is_return=1, return_against=invoice.name,
                      items=[{"item_name": "Služba", "description": "Služba", "qty": -1, "rate": D("99.99"), "uom": "Nos",
                              "income_account": account(self.company, "602")}])
        purchase_invoice(self.company, self.cz, self.no("ONE"), "2026-08-05", 500, "Domestic", received="2026-08-05")
        before = [report.document_line(direction, d, table) for direction, table, rows in report.invoices(self.company, "2026-08")
                  for d in rows]
        self.assertEqual((len(before), report.documents(self.company, "2026-08")), (7, before))
        self.assertEqual(period_lines(self.company, "2026-08")[0],
                         {1: (D("900.00"), D("189.00")), 2: (D("324.40"), D("38.93")), 22: (D(700), D(0)), 40: (D(500), D(105)),
                          50: (D(900), D(0))})


class TestSalesInvoices(CzechVATTestCase):
    def test_v1_domestic_21_period_and_symbol(self):
        zk = customer(f"Odběratel CZ {self.tag}")
        v1 = sales_invoice(self.company, zk, "2026-10-02", 5000, "Domestic", duzp="2026-09-30")
        expected = amounts({"311": (6050, 0), "602": (0, 5000), "343.200": (0, 1050)})
        self.assertEqual(gl("Sales Invoice", v1.name), expected)
        self.assertEqual((v1.cz_vat_period, lines_of(self.company, v1.name)), ("2026-09", {1: (D(5000), D(1050))}))
        # Written separately from the rule (digits of the invoice number without leading zeros), not by calling the code.
        digits = re.sub(r"\D", "", v1.name)[-10:].lstrip("0")
        self.assertEqual(v1.cz_variable_symbol, digits)
        again = frappe.get_doc("Sales Invoice", v1.name)
        again.flags.ignore_validate_update_after_submit = True
        again.save()
        self.assertEqual(gl("Sales Invoice", v1.name), expected)

    def test_draft_can_be_reloaded_saved_and_submitted(self):
        zk = customer(f"Odběratel CZ {self.tag}")
        draft = frappe.get_doc("Sales Invoice", sales_invoice(self.company, zk, "2026-10-03", 1000, "Domestic", submit=False).name)
        draft.save()
        draft.submit()
        self.assertEqual(draft.docstatus, 1)

    def test_v2_reduced_rate_line_2(self):
        zk = customer(f"Odběratel CZ {self.tag}")
        v2 = sales_invoice(self.company, zk, "2026-10-05", 1000, "Domestic", rate=12)
        self.assertEqual(lines_of(self.company, v2.name), {2: (D(1000), D(120))})

    def test_v3_eu_service_line_21_without_tax(self):
        eu = customer(f"EU odberatel {self.tag}", "EUR", self.company)
        v3 = sales_invoice(self.company, eu, "2026-10-06", 100, "EU service (§ 9/1)", currency="EUR", conversion_rate=24.30)
        self.assertEqual((lines_of(self.company, v3.name), gl("Sales Invoice", v3.name)),
                         ({21: (D(2430), D(0))}, amounts({"311.EUR": (2430, 0), "602": (0, 2430)})))

    def test_v4_period_must_be_duzp_period(self):
        zk = customer(f"Odběratel CZ {self.tag}")
        self.assertRejected(lambda: sales_invoice(self.company, zk, "2026-10-02", 100, "Domestic", duzp="2026-09-30",
                                                  period="2026-08", submit=False), "period")
        self.assertRejected(lambda: sales_invoice(self.company, zk, "2026-10-02", 100, "EU service (§ 9/1)", duzp="2026-09-30",
                                                  period="2026-10", submit=False), "belongs to its duzp period")

    def test_discount_on_grand_total(self):
        zk = customer(f"Odběratel CZ {self.tag}")
        v = sales_invoice(self.company, zk, "2026-10-05", 10000, "Domestic", discount_amount=1000, apply_discount_on="Grand Total")
        self.assertEqual((gl("Sales Invoice", v.name), lines_of(self.company, v.name)),
                         (amounts({"311": (11100, 0), "602": (0, D("9173.55")), "343.200": (0, D("1926.45"))}),
                          {1: (D("9173.55"), D("1926.45"))}))


class TestDatesOfCopiedInvoices(CzechVATTestCase):
    """A credit note is a separate supply on the day its reason arose (§ 42(3)(a) of the VAT Act) and a duplicated invoice
    is another supply: neither may take over the dates of the invoice it was made from."""

    def dates(self, doc):
        return tuple(str(doc.get(f) or "") for f in ("cz_duzp", "cz_date_received", "cz_vat_period"))

    def sales_original(self):
        return sales_invoice(self.company, customer(f"Odběratel CZ {self.tag}"), "2026-10-05", 1000, "Domestic")

    def test_sales_credit_note(self):
        from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

        note = make_sales_return(self.sales_original().name)
        self.assertFalse(note.cz_duzp)
        note.posting_date, note.set_posting_time = "2026-11-20", 1
        note.remarks = "Vrácení zboží"
        note.insert()
        note.submit()
        self.assertEqual(self.dates(note), ("2026-11-20", "", "2026-11"))
        self.assertEqual(lines_of(self.company, note.name), {1: (D(-1000), D(-210))})

    def test_duplicated_sales_invoice(self):
        copy = frappe.copy_doc(self.sales_original(), ignore_no_copy=False)
        copy.posting_date, copy.due_date, copy.set_posting_time = "2026-11-07", "2026-11-07", 1
        copy.insert()
        self.assertEqual(self.dates(copy), ("2026-11-07", "", "2026-11"))

    def purchase_original(self, no, supply_type="Domestic", **values):
        return purchase_invoice(self.company, self.cz, self.no(no), "2026-10-05", 1000, supply_type, **values)

    def test_purchase_credit_note_takes_the_date_of_the_suppliers_document(self):
        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

        note = make_debit_note(self.purchase_original("C1", received="2026-10-06").name)
        self.assertEqual(self.dates(note), ("", "", ""))
        note.bill_no, note.bill_date = self.no("C1-DN"), "2026-11-20"
        # The date of receipt is entered again, not silently taken from the original invoice.
        self.assertRejected(frappe.copy_doc(note).insert, "received")
        note.cz_date_received = "2026-11-23"
        note.insert()
        self.assertEqual(self.dates(note), ("2026-11-20", "2026-11-23", "2026-11"))

    def test_purchase_credit_note_without_document_date(self):
        # ERPNext copies the posting date of a purchase invoice, so it must not become the tax point of the credit note.
        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

        note = make_debit_note(self.purchase_original("C2", received="2026-10-06").name)
        note.bill_no, note.cz_date_received = self.no("C2-DN"), "2026-11-23"
        note.insert()
        self.assertEqual(self.dates(note), ("2026-11-23", "2026-11-23", "2026-11"))

    def test_self_assessed_purchase_credit_note_needs_a_date_of_its_own(self):
        # Nothing else asks for a date here: with the copied posting date the note would fall into October unnoticed.
        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

        for no, supply_type, values in (("C3", "Reverse charge (§ 92)", {"cz_reverse_charge_code": "4"}),
                                        ("C4", "EU service (§ 9/1)", {})):
            with self.subTest(supply_type):
                note = make_debit_note(self.purchase_original(no, supply_type, **values).name)
                note.bill_no = self.no(f"{no}-DN")
                self.assertRejected(frappe.copy_doc(note).insert, "date of the supplier's credit note")
                by_receipt = frappe.copy_doc(note)
                by_receipt.cz_date_received = "2026-11-23"
                by_receipt.insert()
                self.assertEqual(self.dates(by_receipt), ("2026-11-23", "2026-11-23", "2026-11"))
                note.bill_date = "2026-11-20"
                note.insert()
                self.assertEqual(self.dates(note), ("2026-11-20", "", "2026-11"))

    def test_purchase_credit_note_without_supply_type(self):
        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

        note = make_debit_note(self.purchase_original("C6", "EU service (§ 9/1)").name)
        note.bill_no, note.cz_vat_supply_type, note.taxes = self.no("C6-DN"), None, []
        self.assertRejected(note.insert, "date of the supplier's credit note")

    def test_ordinary_purchase_invoice_without_document_date(self):
        # The date of receipt moves the deduction (§ 73), not the tax point.
        doc = purchase_invoice(self.company, self.cz, self.no("C5"), None, 1000, "EU service (§ 9/1)",
                               posting_date="2026-11-20", received="2026-12-10")
        self.assertEqual(self.dates(doc), ("2026-11-20", "2026-12-10", "2026-11"))


class TestVATReturnPeriod(CzechVATTestCase):
    def test_october_return_from_all_supply_types(self):
        c, no = self.company, self.no
        p1 = purchase_invoice(c, self.cz, no("R1"), "2026-10-05", 10000, "Domestic", received="2026-10-05")
        purchase_invoice(c, supplier(f"Neplatce {self.tag}"), no("R1c"), "2026-10-12", 4000, "Out of scope")
        purchase_invoice(c, self.cz, no("R1d"), "2026-09-30", 2000, "Domestic", received="2026-10-03")
        purchase_invoice(c, supplier(f"EU R {self.tag}", f"IE9{self.tag}", "EUR", c), no("R2"), "2026-10-06", 100,
                         "EU service (§ 9/1)", currency="EUR", conversion_rate=24.30)
        purchase_invoice(c, supplier(f"US R {self.tag}", None, "USD", c), no("R3"), "2026-10-07", 50,
                         "Third-country service (§ 9/1)", currency="USD", conversion_rate=21)
        purchase_invoice(c, supplier(f"Stavby R {self.tag}", f"CZ8{self.tag}"), no("R4"), "2026-10-08", 20000, "Reverse charge (§ 92)")
        from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note

        note = make_debit_note(p1.name)
        note.bill_no, note.bill_date, note.posting_date, note.set_posting_time = no("R7"), "2026-10-25", "2026-10-25", 1
        note.cz_date_received, note.cz_duzp, note.cz_vat_period = "2026-10-25", "2026-10-25", ""
        note.items[0].rate = 2000
        note.insert()
        note.submit()
        zk = customer(f"Odberatel R {self.tag}")
        sales_invoice(c, zk, "2026-10-02", 5000, "Domestic", duzp="2026-09-30")
        sales_invoice(c, zk, "2026-10-05", 1000, "Domestic", rate=12)
        lines, totals = period_lines(c, "2026-10")
        self.assertEqual(lines, {
            2: (D(1000), D(120)),
            5: (D(2430), D("510.30")), 12: (D(1050), D("220.50")), 10: (D(20000), D(4200)),
            40: (D(10000) - D(2000) + D(2000), D(2100) - D(420) + D(420)),
            43: (D(2430) + D(1050) + D(20000), D("510.30") + D("220.50") + D(4200)),
        })
        # Line 62: 120 + 510 + 221 + 4200 = 5051 (whole CZK per cell); deductions 2100 + 4931 = 7031.
        self.assertEqual([totals[n] for n in (62, 63, 64, 65)], [5051, 7031, 0, 1980])
        september, totals_9 = period_lines(c, "2026-09")
        self.assertEqual((september, totals_9[62], totals_9[64]), ({1: (D(5000), D(1050))}, 1050, 1050))

    def test_report_scope(self):
        for bad in ("2026-13", "2026-1", "říjen", ""):
            self.assertRejected(lambda bad=bad: report.documents(self.company, bad), "YYYY-MM")
        plain = frappe.db.get_value("Company", {"name": ["not like", "CZ Test%"]}, "name")
        if plain:
            self.assertRejected(lambda: report.documents(plain, "2026-10"), "no czech chart")


class TestReceivedInvoiceImport(CzechVATTestCase):
    def payload(self, supplier_, **changes):
        import hashlib

        data = {"company": self.company, "supplier": supplier_, "bill_no": self.no("IMP1"), "bill_date": "2026-10-14",
                "currency": "CZK", "vat_supply_type": "Domestic", "vat_rate": 21, "duzp": "2026-10-14", "date_received": "2026-10-14",
                "file_sha256": hashlib.sha256(f"original pdf {self.tag}".encode()).hexdigest(),
                "items": [{"description": "Služba", "amount": 1000, "account": "518"}]}
        return data | changes

    def test_o1_same_invoice_twice_returns_the_first(self):
        from czech_accounting.api import import_received_invoice

        imp = supplier(f"Importovany {self.tag}", f"CZ5{self.tag}")
        count = lambda: frappe.db.count("Purchase Invoice", {"supplier": imp, "docstatus": ["<", 2]})  # noqa: E731
        a = import_received_invoice(json.dumps(self.payload(imp)))
        b = import_received_invoice(json.dumps(self.payload(imp)))
        self.assertEqual((a["duplicate"], b["duplicate"], b["name"], count()), (False, True, a["name"], 1))
        frappe.get_doc("Purchase Invoice", a["name"]).submit()
        liability = sum(D(str(e.credit)) - D(str(e.debit)) for e in frappe.get_all(
            "GL Entry", filters={"party_type": "Supplier", "party": imp, "is_cancelled": 0}, fields=["debit", "credit"]))
        self.assertEqual(liability, D(1210))
        import hashlib

        other_file = self.payload(imp, file_sha256=hashlib.sha256(b"another scan").hexdigest())
        c = import_received_invoice(other_file)
        self.assertEqual((c["duplicate"], c["name"], count()), (True, a["name"], 1))
        # O2: the fingerprint also guards manual entry
        self.assertRejected(lambda: purchase_invoice(self.company, imp, self.no("IMP1"), "2026-10-14", 1000, "Domestic",
                                                     received="2026-10-14", submit=False), "already recorded")

    def test_s4_foreign_currency_needs_a_rate(self):
        from czech_accounting.api import import_received_invoice

        self.assertRejected(lambda: import_received_invoice(json.dumps(self.payload(self.cz, bill_no=self.no("S6"), currency="EUR", file_sha256=None,
                                                                                    vat_supply_type="EU service (§ 9/1)"))),
                            "exchange rate")
