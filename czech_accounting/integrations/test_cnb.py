# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""ČNB daily rate file (pure, no DB, no network). The fixture is the real file published on
2026-12-18 (ČNB answered the same file for Saturday 2026-12-19)."""
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

import requests

from czech_accounting.integrations import cnb

FIXTURE = (Path(__file__).parent / "testdata" / "cnb_daily_2026-12-18.txt").read_text(encoding="utf-8")


class TestParseDailyRates(unittest.TestCase):
    def test_publication_date_from_first_line(self):
        published, _rates = cnb.parse_daily_rates(FIXTURE)
        self.assertEqual(published, date(2026, 12, 18))

    def test_rate_per_one_unit(self):
        _published, rates = cnb.parse_daily_rates(FIXTURE)
        self.assertEqual(len(rates), 30)
        self.assertEqual(rates["EUR"], D("24.500"))  # EMU|euro|1|EUR|24,500
        self.assertEqual(rates["USD"], D("22.878"))
        self.assertEqual(rates["JPY"], D("0.14167"))  # Japonsko|jen|100|JPY|14,167
        self.assertEqual(rates["IDR"], D("0.001243"))  # Indonesie|rupie|1000|IDR|1,243

    def test_rates_are_decimal(self):
        _published, rates = cnb.parse_daily_rates(FIXTURE)
        self.assertTrue(all(isinstance(rate, D) for rate in rates.values()))

    def test_windows_line_endings(self):
        self.assertEqual(cnb.parse_daily_rates(FIXTURE.replace("\n", "\r\n")), cnb.parse_daily_rates(FIXTURE))

    def test_malformed_input_is_rejected(self):
        header = "18.12.2026 #243\nzemě|měna|množství|kód|kurz\n"
        for text in (
            "",
            header,
            "<html>Chyba</html>\nzemě|měna|množství|kód|kurz\nEMU|euro|1|EUR|24,500",
            "31.02.2026 #1\nzemě|měna|množství|kód|kurz\nEMU|euro|1|EUR|24,500",
            "18.12.2026 #243\ncountry|currency|amount|code|rate\nEMU|euro|1|EUR|24,500",
            header + "EMU|euro|1|EUR",
            header + "EMU|euro|1|EUR|abc",
            header + "EMU|euro|0|EUR|24,500",
            header + "EMU|euro|1|EUR|-24,500",
            header + "EMU|euro|1|EURO|24,500",
        ):
            with self.subTest(text=text), self.assertRaises(cnb.CNBRateError):
                cnb.parse_daily_rates(text)


class TestFetchDailyRates(unittest.TestCase):
    def test_requests_the_day_in_czech_format(self):
        response = mock.Mock(text=FIXTURE)
        with mock.patch("requests.get", return_value=response) as get:
            published, rates = cnb.fetch_daily_rates(date(2026, 12, 19))
        get.assert_called_once_with(cnb.DAILY_URL, params={"date": "19.12.2026"}, timeout=10)
        self.assertEqual(response.encoding, "utf-8")
        self.assertEqual(published, date(2026, 12, 18))  # Saturday answers with Friday's publication
        self.assertEqual(rates["EUR"], D("24.500"))

    def test_network_error_becomes_translatable_error(self):
        with mock.patch("requests.get", side_effect=requests.Timeout("read timed out")):
            with self.assertRaises(cnb.CNBRateError) as caught:
                cnb.fetch_daily_rates(date(2026, 12, 18))
        self.assertEqual(caught.exception.template, "ČNB exchange rates for {0} could not be downloaded: {1}")
        self.assertEqual(caught.exception.args_, ("2026-12-18", "read timed out"))

    def test_http_error_becomes_translatable_error(self):
        response = mock.Mock()
        response.raise_for_status.side_effect = requests.HTTPError("503 Server Error")
        with mock.patch("requests.get", return_value=response), self.assertRaises(cnb.CNBRateError):
            cnb.fetch_daily_rates(date(2026, 12, 18))

    def test_unexpected_body_is_rejected(self):
        with mock.patch("requests.get", return_value=mock.Mock(text="<html>maintenance</html>")):
            with self.assertRaises(cnb.CNBRateError):
                cnb.fetch_daily_rates(date(2026, 12, 18))


class TestBusinessDays(unittest.TestCase):
    def test_weekends_are_skipped(self):
        # Fri 2026-12-18 .. Tue 2026-12-22
        self.assertEqual(cnb.business_days(date(2026, 12, 18), date(2026, 12, 22)),
                         [date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 22)])


if __name__ == "__main__":
    unittest.main()
