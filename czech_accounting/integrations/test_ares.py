# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""ARES lookup (pure, no DB, no network). Fixtures are trimmed real ARES responses from 2026-12-19."""
import unittest
from unittest import mock

import requests

from czech_accounting.integrations import ares

# Street, house and orientation number, DIČ.
MINISTRY_OF_FINANCE = {
    "ico": "00006947",
    "obchodniJmeno": "Ministerstvo financí",
    "dic": "CZ00006947",
    "sidlo": {
        "kodStatu": "CZ", "nazevStatu": "Česká republika", "nazevObce": "Praha", "nazevMestskehoObvodu": "Praha 1",
        "nazevUlice": "Letenská", "cisloDomovni": 525, "cisloOrientacni": 15, "nazevCastiObce": "Malá Strana",
        "psc": 11800, "textovaAdresa": "Letenská 525/15, Malá Strana, 11800 Praha 1", "typCisloDomovni": 1,
    },
}
# Orientation number with a letter.
ASSECO = {
    "ico": "27074358",
    "obchodniJmeno": "Asseco Central Europe, a.s.",
    "dic": "CZ27074358",
    "sidlo": {
        "kodStatu": "CZ", "nazevObce": "Praha", "nazevUlice": "Budějovická", "cisloDomovni": 778,
        "cisloOrientacni": 3, "cisloOrientacniPismeno": "a", "nazevCastiObce": "Michle", "psc": 14000,
        "textovaAdresa": "Budějovická 778/3a, Michle, 14000 Praha 4", "typCisloDomovni": 1,
    },
}
# No DIČ, no street: the part of the municipality stands before the house number.
VILLAGE = {
    "ico": "00249017",
    "obchodniJmeno": "Obec Salačova Lhota",
    "sidlo": {
        "kodStatu": "CZ", "nazevObce": "Salačova Lhota", "cisloDomovni": 32, "nazevCastiObce": "Salačova Lhota",
        "psc": 39501, "textovaAdresa": "č.p. 32, 39501 Salačova Lhota", "typCisloDomovni": 1,
    },
}


def response(status_code, payload=None):
    reply = mock.Mock(status_code=status_code)
    reply.json.return_value = payload
    return reply


class TestValidIco(unittest.TestCase):
    def test_known_valid(self):
        for ico in ("27074358", "00006947", "00249017", "25596641"):
            self.assertTrue(ares.valid_ico(ico), ico)

    def test_wrong_check_digit(self):
        for ico in ("27074359", "00006948", "12345678"):
            self.assertFalse(ares.valid_ico(ico), ico)

    def test_check_digit_when_remainder_is_0_or_1(self):
        # 0000210: 2*4 + 1*3 = 11, remainder 0 -> check digit (11 - 0) % 10 = 1
        self.assertTrue(ares.valid_ico("00002101"))
        self.assertFalse(ares.valid_ico("00002100"))
        # 0000300: 3*4 = 12, remainder 1 -> check digit (11 - 1) % 10 = 0
        self.assertTrue(ares.valid_ico("00003000"))
        self.assertFalse(ares.valid_ico("00003001"))

    def test_wrong_shape(self):
        for ico in ("", "2707435", "270743580", "2707435a", "2707 4358", "２７０７４３５８", None):
            self.assertFalse(ares.valid_ico(ico), ico)


class TestParseSubject(unittest.TestCase):
    def test_company_with_tax_id_and_orientation_number(self):
        self.assertEqual(ares.parse_subject(MINISTRY_OF_FINANCE), {
            "ico": "00006947",
            "name": "Ministerstvo financí",
            "tax_id": "CZ00006947",
            "address_line1": "Letenská 525/15",
            "city": "Praha",
            "pincode": "11800",
            "country": "Czech Republic",
            "text_address": "Letenská 525/15, Malá Strana, 11800 Praha 1",
        })

    def test_orientation_number_letter(self):
        self.assertEqual(ares.parse_subject(ASSECO)["address_line1"], "Budějovická 778/3a")

    def test_without_tax_id_and_street(self):
        subject = ares.parse_subject(VILLAGE)
        self.assertEqual(subject["tax_id"], "")
        self.assertEqual(subject["address_line1"], "Salačova Lhota 32")
        self.assertEqual((subject["city"], subject["pincode"]), ("Salačova Lhota", "39501"))

    def test_evidence_number(self):
        data = {"ico": "00249017", "sidlo": {"nazevCastiObce": "Lhotka", "cisloDomovni": 7, "typCisloDomovni": 2}}
        self.assertEqual(ares.parse_subject(data)["address_line1"], "Lhotka č.ev. 7")


class TestFetchSubject(unittest.TestCase):
    def test_invalid_ico_does_not_call_ares(self):
        with mock.patch.object(ares.requests, "get") as get:
            with self.assertRaises(ares.AresError) as caught:
                ares.fetch_subject("27074359")
        get.assert_not_called()
        self.assertEqual(caught.exception.template, "{0} is not a valid IČO.")
        self.assertEqual(caught.exception.args_, ("27074359",))

    def test_found(self):
        with mock.patch.object(ares.requests, "get", return_value=response(200, ASSECO)) as get:
            subject = ares.fetch_subject(" 2707 4358 ")
        self.assertEqual(subject["name"], "Asseco Central Europe, a.s.")
        self.assertEqual(get.call_args.args[0], ares.ARES_URL.format("27074358"))
        self.assertEqual(get.call_args.kwargs["timeout"], 10)

    def test_not_found(self):
        with mock.patch.object(ares.requests, "get", return_value=response(404, {"kod": "NENALEZENO"})):
            with self.assertRaises(ares.AresError) as caught:
                ares.fetch_subject("00000019")
        self.assertEqual(caught.exception.template, "ARES has no subject with IČO {0}.")

    def test_server_error(self):
        with mock.patch.object(ares.requests, "get", return_value=response(500)):
            with self.assertRaises(ares.AresError) as caught:
                ares.fetch_subject("27074358")
        self.assertEqual(caught.exception.args_, (500,))

    def test_network_error(self):
        with mock.patch.object(ares.requests, "get", side_effect=requests.Timeout("timed out")):
            with self.assertRaises(ares.AresError) as caught:
                ares.fetch_subject("27074358")
        self.assertEqual(caught.exception.template, "ARES is not reachable: {0}")

    def test_unreadable_response(self):
        reply = response(200)
        reply.json.side_effect = ValueError("not json")
        with mock.patch.object(ares.requests, "get", return_value=reply):
            with self.assertRaises(ares.AresError):
                ares.fetch_subject("27074358")


if __name__ == "__main__":
    unittest.main()
