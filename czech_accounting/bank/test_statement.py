# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Bank statement parser (pure, no DB). Expected values are written by hand, not computed by the code under test."""
import unittest
from datetime import date
from decimal import Decimal as D

from czech_accounting.bank import statement
from czech_accounting.bank.samples import CAMT_02 as CAMT
from czech_accounting.bank.samples import CAMT_08, IBAN

CSV = ("Datum;Částka;Měna;Variabilní symbol;Protiúčet;Název protiúčtu;Zpráva;ID transakce\n"
       "12.10.2026;6 050,00;CZK;0042;123456789/0800;Odběratel;Úhrada;T-1\n"
       "14.10.2026;-100,00;CZK;;;;Káva;\n14.10.2026;-100,00;CZK;;;;Káva;\n").encode()


class TestStatement(unittest.TestCase):
    def test_csv_reads_czech_format_and_symbol_without_zeros(self):
        rows = statement.parse(CSV, "v.csv", IBAN)
        self.assertEqual([(x.date, x.amount, x.variable_symbol) for x in rows],
                         [(date(2026, 10, 12), D("6050.00"), "42"), (date(2026, 10, 14), D("-100.00"), ""),
                          (date(2026, 10, 14), D("-100.00"), "")])

    def test_two_identical_payments_have_different_fingerprints(self):
        self.assertEqual(len({x.fingerprint for x in statement.parse(CSV, "v.csv", IBAN)}), 3)

    def test_fingerprints_are_stable(self):
        # Fingerprints are stored on Bank Transaction.cz_transaction_hash; changing the formula would
        # re-import already imported statements as duplicates.
        self.assertEqual([x.fingerprint for x in statement.parse(CSV, "v.csv", IBAN)],
                         ["29df598722b24ec4e86dccdad14869dee2f1b93e44c08404722d53e6c760357d",
                          "4606cea884a84b61ce441068f0cf77ff33c6fd455442a7d34714a99591557214",
                          "79d77aa5052938e45e1e62f33a24308d52c378f23a0759298e91442779bfb085"])

    def test_same_amount_written_differently_gives_same_fingerprint(self):
        a = "Datum;Částka;Měna\n15.10.2026;-100,00;CZK\n".encode()
        b = "Datum;Částka;Měna\n15.10.2026;-100;CZK\n".encode()
        self.assertEqual(statement.parse(a, "a.csv", IBAN)[0].fingerprint, statement.parse(b, "b.csv", IBAN)[0].fingerprint)

    def test_camt_of_another_account_is_rejected(self):
        with self.assertRaises(statement.StatementError):
            statement.parse(CAMT, "v.xml", "CZ0000000000000000000000")

    def test_camt_status_code_and_pending_entry(self):
        self.assertEqual(len(statement.parse(CAMT_08, "v.xml", IBAN)), 2)
        with self.assertRaisesRegex(statement.StatementError, "no booked entry"):
            statement.parse(CAMT_08.replace(b"<Cd>BOOK</Cd>", b"<Cd>PDNG</Cd>"), "v.xml", IBAN)

    def test_camt_pending_entry_is_skipped_booked_stays(self):
        rows = statement.parse(CAMT_08.replace(b"<Cd>BOOK</Cd>", b"<Cd>PDNG</Cd>", 1), "v.xml", IBAN)
        self.assertEqual([(x.bank_reference, x.amount) for x in rows], [("E-2", D("-100.00"))])

    def test_camt08_counterparty_name_and_value_date(self):
        # Booking date (20 Oct) wins over value date (23 Oct); the outgoing entry has only ValDt/DtTm.
        rows = statement.parse(CAMT_08, "v.xml", IBAN)
        self.assertEqual([(x.amount, x.counterparty_name, x.date) for x in rows],
                         [(D("826.45"), "Odběratel", date(2026, 10, 20)), (D("-100.00"), "Dodavatel", date(2026, 10, 22))])

    def test_camt_without_direction_is_rejected(self):
        with self.assertRaisesRegex(statement.StatementError, "CdtDbtInd"):
            statement.parse(CAMT.replace(b"<CdtDbtInd>CRDT</CdtDbtInd><Sts>", b"<Sts>", 1), "v.xml", IBAN)

    def test_camt053(self):
        rows = statement.parse(CAMT, "v.xml", IBAN)
        self.assertEqual([x.date for x in rows], [date(2026, 10, 20), date(2026, 10, 21)])
        self.assertEqual([(x.amount, x.variable_symbol, x.bank_reference, x.counterparty_name) for x in rows],
                         [(D("826.45"), "42", "C-1", ""), (D("-100.00"), "", "D-1", "Dodavatel")])

    def test_bad_amount_rejects_whole_statement(self):
        with self.assertRaises(statement.StatementError):
            statement.parse(CSV + b"16.10.2026;not-a-number;CZK;;;;X;T-4\n", "v.csv", IBAN)

    def test_row_error_names_the_row(self):
        with self.assertRaisesRegex(statement.StatementError, "Row 5: Invalid amount 'x'"):
            statement.parse(CSV + b"16.10.2026;x;CZK;;;;X;T-4\n", "v.csv", IBAN)

    def test_amount_unambiguous_or_rejected(self):
        for text, expected in [("1.234,56", D("1234.56")), ("1,234.56", D("1234.56")), ("-100,5", D("-100.5")),
                               ("1 000,00", D("1000.00")), ("1\u00a0234,50", D("1234.50")), ("1\u202f234 567,5", D("1234567.5")),
                               ("1 234,567", D("1234.567"))]:
            self.assertEqual(statement._amount(text), expected, text)
        for text in ["1,234", "1.234", "NaN", "Infinity", "0", "1.2.3,4", "1,23,456.7", "--5", "1e3", "12 34,50", "1 2345,6", "1 000 00,5"]:
            with self.assertRaises(statement.StatementError, msg=text):
                statement._amount(text)

    def test_camt_amount_is_xml_decimal(self):
        self.assertEqual(statement.parse(CAMT.replace(b">826.45<", b">826.450<"), "v.xml", IBAN)[0].amount, D("826.45"))
        for good in (b"+826.45", b"826.", b"826.45"):
            self.assertEqual(statement.parse(CAMT.replace(b">826.45<", b">" + good + b"<"), "v.xml", IBAN)[0].amount,
                             D(good.decode().lstrip("+").rstrip(".")))
        for bad in (b"826,45", b"1 826.45", b"8.2645E2", b"-826.45", b"NaN"):
            with self.assertRaises(statement.StatementError, msg=bad):
                statement.parse(CAMT.replace(b">826.45<", b">" + bad + b"<"), "v.xml", IBAN)

    def test_xml_with_doctype_is_rejected(self):
        with self.assertRaises(statement.StatementError):
            statement.parse(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]>' + CAMT.split(b"?>", 1)[1], "v.xml", IBAN)

    def test_unknown_format(self):
        with self.assertRaises(statement.StatementError):
            statement.parse(b"abc", "v.pdf", IBAN)
