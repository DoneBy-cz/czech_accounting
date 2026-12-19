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
        frappe.db.set_value("Company", cls.company, {
            "exchange_gain_loss_account": account(cls.company, "563"),
            "default_advance_paid_account": account(cls.company, "314"),
            "book_advance_payments_in_separate_party_account": 1,
        })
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
