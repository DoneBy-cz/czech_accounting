# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Czech VAT rules and return lines (pure, no DB). Expected values are written by hand from the VAT Act."""
import unittest
from datetime import date
from decimal import Decimal as D

from czech_accounting.vat import return_lines
from czech_accounting.vat import rules as r


class TestVATPeriod(unittest.TestCase):
    def test_deduction_at_earliest_in_period_of_receipt(self):
        # § 73(2): DUZP 30 Sep, invoice received 3 Oct => deduction at the earliest in 2026-10.
        self.assertEqual(r.earliest_period(r.INPUT, r.DOMESTIC, "2026-09-30", "2026-10-03"), "2026-10")

    def test_self_assessment_is_in_duzp_period(self):
        self.assertEqual(r.earliest_period(r.INPUT, r.EU_SERVICE, "2026-09-30", "2026-10-03"), "2026-09")

    def test_period_before_receipt_is_rejected(self):
        with self.assertRaises(r.VATRuleError):
            r.validate_period(r.INPUT, r.DOMESTIC, "2026-09", "2026-09-30", "2026-10-03")

    def test_later_deduction_period_is_allowed(self):
        r.validate_period(r.INPUT, r.DOMESTIC, "2026-11", "2026-09-30", "2026-10-03")

    def test_sales_invoice_cannot_move_to_another_period(self):
        with self.assertRaises(r.VATRuleError):
            r.validate_period(r.OUTPUT, r.DOMESTIC, "2026-10", "2026-09-30", None)

    def test_untaxed_supply_with_return_line_has_fixed_period(self):
        # An EU service (line 21) belongs to its DUZP period even though it has no tax.
        with self.assertRaises(r.VATRuleError):
            r.validate_period(r.OUTPUT, r.EU_SERVICE, "2026-10", "2026-09-30", None)
        r.validate_period(r.OUTPUT, r.EU_SERVICE, "2026-09", "2026-09-30", None)

    def test_out_of_scope_period_is_free(self):
        r.validate_period(r.OUTPUT, r.OUT_OF_SCOPE, "2026-11", "2026-09-30", None)

    def test_period_form(self):
        with self.assertRaises(r.VATRuleError):
            r.validate_period(r.OUTPUT, r.DOMESTIC, "2026-13", "2026-09-30", None)

    def test_rate_15_is_abolished(self):
        with self.assertRaises(r.VATRuleError):
            r.rate_key(15)

    def test_supply_type_must_fit_direction(self):
        with self.assertRaises(r.VATRuleError):
            r.regime(r.INPUT, r.EU_SUPPLY)
        with self.assertRaises(r.VATRuleError):
            r.regime(r.OUTPUT, r.EU_ACQUISITION)


class TestIdentification(unittest.TestCase):
    def test_variable_symbol_from_invoice_number(self):
        self.assertEqual(r.variable_symbol("FV-2026/0042"), "20260042")

    def test_variable_symbol_has_at_most_ten_digits_without_leading_zeros(self):
        self.assertEqual(r.variable_symbol("ACC-SINV-2026-00001234567"), "1234567")
        self.assertEqual(r.variable_symbol("0042"), "42")

    def test_variable_symbol_one_form_everywhere(self):
        self.assertEqual((r.variable_symbol("0042"), r.variable_symbol(" VS 0042 "), r.variable_symbol("FV/42")), ("42", "42", "42"))

    def test_document_hash_ignores_spaces_and_case(self):
        a = r.document_hash("CZ 1000 0001", "fv 1", "2026-10-05", "czk", "12100")
        b = r.document_hash("CZ10000001", "FV1", date(2026, 10, 5), "CZK", D("12100.00"))
        self.assertEqual(a, b)

    def test_document_hash_is_stable(self):
        # Stored on Purchase Invoice.cz_document_hash; a changed formula would let duplicates of recorded invoices through.
        self.assertEqual(r.document_hash("CZ10000001", "FV1", "2026-10-05", "CZK", "12100"),
                         "f7e3a657cf4977f0a70d3f26649be7c8290b2ce1e66252733907ca4d992299cb")

    def test_document_hash_changes_with_amount(self):
        self.assertNotEqual(r.document_hash("CZ10000001", "FV1", "2026-10-05", "CZK", "12100"),
                            r.document_hash("CZ10000001", "FV1", "2026-10-05", "CZK", "12100.01"))

    def test_cell_rounding_half_away_from_zero(self):
        self.assertEqual((r.round_czk("2.5"), r.round_czk("-2.5"), r.round_czk("510.30")), (3, -3, 510))


class TestTaxRows(unittest.TestCase):
    def test_self_assessed_purchase_debits_input_and_credits_output(self):
        rows = r.expected_tax_rows(r.INPUT, r.REVERSE_CHARGE, 21)
        self.assertEqual([(x["account_number"], x["add_deduct_tax"]) for x in rows], [("343.100", "Add"), ("343.200", "Deduct")])

    def test_untaxed_supply_has_no_tax_row(self):
        self.assertEqual(r.expected_tax_rows(r.OUTPUT, r.EU_SERVICE, 21), [])


class TestReturnLines(unittest.TestCase):
    def lines(self, docs):
        return {n: (v["base"], v["tax"]) for n, v in return_lines.build(docs)["lines"].items()}

    def test_domestic_21(self):
        self.assertEqual(self.lines([dict(direction=r.INPUT, supply_type=r.DOMESTIC, rate=21, base="10000", tax="2100")]),
                         {40: (D(10000), D(2100))})

    def test_eu_service_is_on_lines_5_and_43(self):
        self.assertEqual(self.lines([dict(direction=r.INPUT, supply_type=r.EU_SERVICE, rate=21, base="2430", tax="510.30")]),
                         {5: (D(2430), D("510.30")), 43: (D(2430), D("510.30"))})

    def test_third_country_service_line_12(self):
        self.assertEqual(set(self.lines([dict(direction=r.INPUT, supply_type=r.THIRD_COUNTRY_SERVICE, rate=21, base="1050",
                                              tax="220.50")])), {12, 43})

    def test_reverse_charge_line_10(self):
        self.assertEqual(set(self.lines([dict(direction=r.INPUT, supply_type=r.REVERSE_CHARGE, rate=21, base="20000", tax="4200")])),
                         {10, 43})

    def test_lines_43_44_sum_rounded_self_assessment_lines(self):
        # Made-up amounts where the sum of rounded cells differs from the rounded sum, for both rates.
        docs = [dict(direction=r.INPUT, supply_type=r.EU_SERVICE, rate=21, base="10.10", tax="2.12"),
                dict(direction=r.INPUT, supply_type=r.THIRD_COUNTRY_SERVICE, rate=21, base="11.40", tax="2.39"),
                dict(direction=r.INPUT, supply_type=r.EU_SERVICE, rate=12, base="10.10", tax="1.21"),
                dict(direction=r.INPUT, supply_type=r.THIRD_COUNTRY_SERVICE, rate=12, base="11.40", tax="1.37")]
        result = return_lines.build(docs)
        cells = {n: (c["base_czk"], c["tax_czk"]) for n, c in result["lines"].items()}
        self.assertEqual(cells, {5: (10, 2), 12: (11, 2), 6: (10, 1), 13: (11, 1), 43: (21, 4), 44: (21, 2)})
        self.assertEqual([result["totals"][n] for n in (46, 62, 63, 64, 65)], [6, 6, 6, 0, 0])

    def test_non_payer_has_no_line(self):
        self.assertEqual(self.lines([dict(direction=r.INPUT, supply_type=r.OUT_OF_SCOPE, rate=21, base="4000", tax="0")]), {})

    def test_credit_note_is_subtracted_on_line_40(self):
        docs = [dict(direction=r.INPUT, supply_type=r.DOMESTIC, rate=21, base="10000", tax="2100"),
                dict(direction=r.INPUT, supply_type=r.DOMESTIC, rate=21, base="-2000", tax="-420")]
        self.assertEqual(self.lines(docs), {40: (D(8000), D(1680))})

    def test_sales_21_and_12(self):
        docs = [dict(direction=r.OUTPUT, supply_type=r.DOMESTIC, rate=21, base="5000", tax="1050"),
                dict(direction=r.OUTPUT, supply_type=r.DOMESTIC, rate=12, base="1000", tax="120")]
        self.assertEqual(self.lines(docs), {1: (D(5000), D(1050)), 2: (D(1000), D(120))})

    def test_eu_service_supplied_is_on_line_21_without_tax(self):
        self.assertEqual(self.lines([dict(direction=r.OUTPUT, supply_type=r.EU_SERVICE, rate=21, base="2430", tax="0")]),
                         {21: (D(2430), D(0))})

    def test_exempt_without_credit_is_on_line_50(self):
        self.assertEqual(self.lines([dict(direction=r.OUTPUT, supply_type=r.EXEMPT_WITHOUT_CREDIT, rate=21, base="900", tax="0")]),
                         {50: (D(900), D(0))})

    def test_tax_on_untaxed_supply_is_an_error(self):
        with self.assertRaises(r.VATRuleError):
            return_lines.build([dict(direction=r.INPUT, supply_type=r.OUT_OF_SCOPE, rate=21, base="100", tax="21")])

    def test_totals_own_tax_and_excess_deduction(self):
        totals = return_lines.build([dict(direction=r.OUTPUT, supply_type=r.DOMESTIC, rate=21, base="5000", tax="1050"),
                                     dict(direction=r.INPUT, supply_type=r.DOMESTIC, rate=21, base="10000", tax="2100")])["totals"]
        self.assertEqual((totals[62], totals[63], totals[64], totals[65]), (1050, 2100, 0, 1050))
