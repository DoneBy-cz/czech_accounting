"""Unit tests for the QR Platba (SPAYD) string; pure, no bench needed."""

import datetime
import unittest

from czech_accounting.qr_payment import spayd

IBAN = "CZ6508000000192000145399"


class TestSpayd(unittest.TestCase):
    def test_czk_with_variable_symbol(self):
        self.assertEqual(
            spayd("cz65 0800 0000 1920 0014 5399", 480.55, variable_symbol="2026000123"),
            "SPD*1.0*ACC:CZ6508000000192000145399*AM:480.55*CC:CZK*X-VS:2026000123",
        )

    def test_eur_with_bic(self):
        self.assertEqual(
            spayd("CZ5855000000001265098001", 1200, "eur", bic="rzbcczpp"),
            "SPD*1.0*ACC:CZ5855000000001265098001+RZBCCZPP*AM:1200.00*CC:EUR",
        )

    def test_due_date_and_message(self):
        expected = "SPD*1.0*ACC:CZ6508000000192000145399*AM:10.00*CC:CZK*X-VS:42*DT:20270115*MSG:Faktura ACC-SINV-2026-00001"
        self.assertEqual(spayd(IBAN, "10", variable_symbol="42", message="Faktura ACC-SINV-2026-00001",
                               due_date=datetime.date(2027, 1, 15)), expected)
        self.assertEqual(spayd(IBAN, "10", variable_symbol="42", message="Faktura ACC-SINV-2026-00001",
                               due_date="2027-01-15"), expected)

    def test_message_escapes_star_and_percent(self):
        self.assertEqual(spayd(IBAN, 1, message="A*B 5%"),
                         "SPD*1.0*ACC:CZ6508000000192000145399*AM:1.00*CC:CZK*MSG:A%2AB 5%25")

    def test_message_without_diacritics_and_trimmed_to_60(self):
        self.assertTrue(spayd(IBAN, 1, message="Platba za elektřinu").endswith("*MSG:Platba za elektrinu"))
        self.assertTrue(spayd(IBAN, 1, message="x" * 80).endswith("*MSG:" + "x" * 60))

    def test_rounds_amount_to_two_decimals(self):
        self.assertIn("*AM:100.01*", spayd(IBAN, 100.005))
        self.assertIn("*AM:0.01*", spayd(IBAN, "0.005"))
        self.assertIn("*AM:99.99*", spayd(IBAN, 99.994))

    def test_amount_bounds(self):
        self.assertIn("*AM:9999999.99*", spayd(IBAN, "9999999.99"))
        for amount in (0, -1, "0.004", "10000000", "9999999.995", "abc"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                spayd(IBAN, amount)

    def test_rejects_bad_iban_checksum(self):
        for iban in ("CZ6508000000192000145398", "CZ65", "", None):
            with self.subTest(iban=iban), self.assertRaises(ValueError):
                spayd(iban, 1)

    def test_rejects_bad_symbol_currency_bic_and_date(self):
        for kwargs in ({"variable_symbol": "12345678901"}, {"variable_symbol": "12A"}, {"currency": "KC"},
                       {"bic": "RZB*"}, {"due_date": "15.1.2027"}):
            with self.subTest(**kwargs), self.assertRaises(ValueError):
                spayd(IBAN, 1, **kwargs)


if __name__ == "__main__":
    unittest.main()
