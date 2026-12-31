# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Pohoda XML (pure, no DB). Expected values are written by hand; all parties and numbers are invented.

The official schemas are Stormware's and are not part of this repository: the schema test downloads them and is
skipped when they cannot be reached. ``docs/guides/pohoda-export-sample.xml`` is the output for ``SAMPLE``.
"""
import copy
import os
import re
import tempfile
import unittest
import urllib.request
import xml.etree.ElementTree as ET
from decimal import Decimal as D

from czech_accounting.pohoda import data_pack
from czech_accounting.vat import rules

try:
    from lxml import etree as lxml_etree
except ImportError:
    lxml_etree = None

SCHEMAS = "https://www.stormware.cz/schema/version_2/"
SAMPLE_FILE = os.path.join(os.path.dirname(__file__), "..", "..", "docs", "guides", "pohoda-export-sample.xml")
NS = {"dat": data_pack.DAT, "inv": data_pack.INV, "typ": data_pack.TYP}
ICO = "12345678"
CZECH = {"company": "Žluťoučký kůň s.r.o.", "street": "Příčná 12/3", "city": "Ústí nad Labem", "zip": "400 01",
         "country": "CZ", "ico": "87654321", "dic": "CZ87654321"}
GERMAN = {"company": "Müller Straßenbau GmbH", "street": "Hauptstraße 5", "city": "Köln", "zip": "50667", "country": "DE",
          "ico": None, "dic": "DE999999999"}


def invoice(number, day, items, net_total, tax, total, grand_total=None, **values):
    return {
        "number": number, "is_return": False, "original_number": None, "original_variable_symbol": None,
        "variable_symbol": rules.variable_symbol(number), "issue_date": day, "duzp": day, "vat_date": day,
        "due_date": "2026-11-30", "supply_type": rules.DOMESTIC, "rate": "21", "currency": "CZK", "conversion_rate": 1,
        "partner": CZECH, "net_total": net_total, "tax": tax, "total": total,
        "grand_total": total if grand_total is None else grand_total,
        "items": [{"text": text, "qty": qty, "unit": unit, "amount": amount} for text, qty, unit, amount in items], **values}


SAMPLE = [
    invoice("FV-2026-0001", "2026-11-05", [("Údržba webu", 10, "hod", 1001.00), ("Školení účetních", 3, "ks", 333.34)],
            1334.34, 280.21, 1615, 1614.55),
    invoice("FV-2026-0002", "2026-11-06", [("Učebnice A", 1, "ks", 10.04), ("Učebnice B", 1, "ks", 10.04),
                                           ("Učebnice C", 1, "ks", 10.04)], 30.12, 3.61, 33.73, rate="12"),
    invoice("FV-2026-0003", "2026-11-20", [("Údržba webu", -1, "hod", -100.10)], -100.10, -21.02, -121, -121.12,
            is_return=True, original_number="FV-2026-0001", original_variable_symbol="20260001"),
    invoice("FV-2026-0004", "2026-11-21", [("Dřevěný stůl", 2, "ks", 1000)], 1000, 0, 1000, supply_type=rules.EU_SUPPLY,
            currency="EUR", conversion_rate=24.305, partner=GERMAN),
]


def build(*invoices):
    return ET.fromstring(file_of(invoices))


def file_of(invoices, note="ERPNext 2026-11"):
    return data_pack.build(ICO, [data_pack.data_pack_item(i) for i in invoices], note)


def texts(root, path):
    return [e.text for e in root.findall(path, NS)]


def changed(n, **values):
    return {**copy.deepcopy(SAMPLE[n]), **values}


class TestDataPack(unittest.TestCase):
    def assertRefused(self, invoice, message):
        with self.assertRaises(rules.VATRuleError) as ctx:
            build(invoice)
        self.assertIn(message, str(ctx.exception))

    def test_header(self):
        root = build(SAMPLE[0])
        self.assertEqual(root.get("ico"), ICO)
        header = "dat:dataPackItem/inv:invoice/inv:invoiceHeader/"
        for path, expected in {
            "inv:invoiceType": "issuedInvoice", "inv:number/typ:numberRequested": "FV-2026-0001", "inv:symVar": "20260001",
            "inv:date": "2026-11-05", "inv:dateTax": "2026-11-05", "inv:dateDue": "2026-11-30",
            "inv:classificationVAT/typ:ids": "UD", "inv:text": "Faktura FV-2026-0001",
        }.items():
            self.assertEqual(texts(root, header + path), [expected], path)
        address = root.find(header + "inv:partnerIdentity/typ:address", NS)
        self.assertEqual(["".join(e.itertext()).strip() for e in address],
                         ["Žluťoučký kůň s.r.o.", "Ústí nad Labem", "Příčná 12/3", "400 01", "87654321", "CZ87654321", "CZ"])

    def test_repeated_import_is_recognisable(self):
        first, second = build(SAMPLE[0]), build(*SAMPLE)
        self.assertEqual(first.get("id"), second.get("id"))
        self.assertEqual([i.get("id") for i in second], ["FV-2026-0001", "FV-2026-0002", "FV-2026-0003", "FV-2026-0004"])
        self.assertEqual({e.get("checkDuplicity") for e in second.iter(f"{{{data_pack.TYP}}}numberRequested")}, {"true"})

    def test_items_and_rounding(self):
        root = build(SAMPLE[0])
        item = "dat:dataPackItem/inv:invoice/inv:invoiceDetail/inv:invoiceItem/"
        self.assertEqual(texts(root, item + "inv:rateVAT"), ["high", "high"])
        self.assertEqual(texts(root, item + "inv:homeCurrency/typ:unitPrice"), ["100.10", "111.113333"])
        self.assertEqual(texts(root, item + "inv:homeCurrency/typ:price"), ["1001.00", "333.34"])
        self.assertEqual(texts(root, item + "inv:homeCurrency/typ:priceVAT"), ["210.21", "70.00"])
        self.assertEqual(texts(root, ".//inv:roundingDocument"), ["math2one"])
        self.assertEqual(texts(root, ".//typ:priceRound"), ["0.45"])

    def test_reduced_rate_keeps_the_posted_vat(self):
        # 3 × 1.20 is 3.60, but ERPNext posted 12 % of 30.12 = 3.61: the haléř goes to one item.
        root = build(SAMPLE[1])
        self.assertEqual(texts(root, ".//inv:rateVAT"), ["low"] * 3)
        self.assertEqual(texts(root, ".//typ:priceVAT"), ["1.21", "1.20", "1.20"])
        self.assertEqual(texts(root, ".//inv:roundingDocument"), ["none"])

    def test_credit_note(self):
        root = build(SAMPLE[2])
        for path, expected in {
            ".//inv:invoiceType": "issuedCorrectiveTax", ".//inv:symPar": "20260001", ".//inv:quantity": "-1",
            ".//inv:text": "Dobropis FV-2026-0003 k faktuře FV-2026-0001", ".//typ:unitPrice": "100.10",
            ".//typ:price": "-100.10", ".//typ:priceVAT": "-21.02", ".//typ:priceRound": "0.12",
            ".//inv:dateKHDPH": "2026-11-20", ".//inv:dateApplicationVAT": "2026-11-20",
        }.items():
            self.assertEqual(texts(root, path)[0], expected, path)

    def test_prices_including_vat(self):
        # 100.00 incl. 21 % = 82.64 + 17.36, while 21 % of 82.64 is 17.35.
        root = build(invoice("FV-1", "2026-11-05", [("Kniha", 1, "ks", 82.64)], 82.64, 17.36, 100))
        self.assertEqual((texts(root, ".//typ:price"), texts(root, ".//typ:priceVAT")), (["82.64"], ["17.36"]))

    def test_foreign_customer(self):
        root = build(SAMPLE[3])
        for path, expected in {
            ".//inv:classificationVAT/typ:ids": "UDdodEU", ".//inv:rateVAT": "none", ".//typ:country/typ:ids": "DE",
            ".//typ:dic": "DE999999999", ".//typ:currency/typ:ids": "EUR", ".//typ:rate": "24.305", ".//typ:priceSum": "1000.00",
            ".//inv:foreignCurrency/typ:price": "1000.00",
        }.items():
            self.assertEqual(texts(root, path), [expected], path)
        self.assertEqual(texts(root, ".//inv:homeCurrency"), [])

    def test_totals_equal_the_invoice(self):
        for item, expected in zip(build(*SAMPLE), ("1615.00", "33.73", "-121.00", "1000.00")):
            amounts = sum(D(t) for tag in ("price", "priceVAT", "priceRound") for t in texts(item, f".//typ:{tag}"))
            self.assertEqual(amounts, D(expected))

    def rounding(self, net, tax, grand_total, total, **values):
        """Rounding mode, its amount and the amounts of the lines."""
        root = build(invoice("FV-1", "2026-11-05", [("Služba", 1, "ks", net)], net, tax, total, grand_total, **values))
        return [texts(root, f".//{path}") for path in ("inv:roundingDocument", "typ:priceRound", "typ:price")]

    def test_half_a_koruna_is_rounded_down_like_in_erpnext(self):
        self.assertEqual(self.rounding(99.59, 20.91, 120.5, 120), [["down2one"], ["-0.50"], ["99.59"]])
        # No Pohoda mode is surely the same for a negative half, so the rounding is a line outside VAT.
        self.assertEqual(self.rounding(-99.59, -20.91, -120.5, -120), [["none"], ["0.00"], ["-99.59", "0.50"]])

    def test_haler_of_a_discount_on_the_total(self):
        self.assertEqual(self.rounding(2486.12, 298.33, 2784.46, 2784, rate="12"), [["math2one"], ["-0.45"], ["2486.12"]])
        self.assertEqual(self.rounding(2486.12, 298.33, 2784.46, 2784.46, rate="12"), [["none"], ["0.00"], ["2486.12", "0.01"]])
        # The haléř decides about the koruna: 100.50 with VAT, but 100.51 in ERPNext.
        self.assertEqual(self.rounding(83.06, 17.44, 100.51, 101), [["none"], ["0.00"], ["83.06", "0.50"]])
        self.assertEqual(self.rounding(2486.12, 298.33, 2784.46, 2784.46, rate="12", currency="EUR")[2], ["2486.12", "0.01"])

    def test_rounding_line_is_outside_vat(self):
        root = build(invoice("FV-1", "2026-11-05", [("Služba", 1, "ks", 100)], 100, 21, 121.01))
        line = root.findall(".//inv:invoiceItem", NS)[1]
        self.assertEqual(["".join(e.itertext()).strip() for e in line if e.tag != f"{{{data_pack.INV}}}homeCurrency"],
                         ["Zaokrouhlení", "1", "false", "none", "UN"])

    def test_control_characters(self):
        root = build(invoice("FV-1", "2026-11-05", [("Kabel\x0b3 m\x00\ufffe", 1, "ks", 100)], 100, 21, 121))
        self.assertEqual(texts(root, ".//inv:invoiceItem/inv:text"), ["Kabel 3 m  "])

    def test_encoding(self):
        xml = file_of([changed(0, partner={**CZECH, "company": "Žluťoučký 東京"})])
        self.assertTrue(xml.startswith(b"<?xml version='1.0' encoding='windows-1250'?>"))
        self.assertIn("Žluťoučký ".encode("cp1250"), xml)
        # A character outside Windows-1250 is escaped, not lost.
        self.assertEqual(texts(ET.fromstring(xml), ".//typ:company"), ["Žluťoučký 東京"])

    def test_what_cannot_be_converted_is_refused(self):
        self.assertRefused(changed(0, supply_type=rules.REVERSE_CHARGE, tax=0, grand_total=1334.34, total=1334), "Reverse charge")
        self.assertRefused(changed(0, tax=300, grand_total=1634.34, total=1634), "does not match the rate")
        self.assertRefused(changed(0, total=1616), "do not add up")
        self.assertRefused(changed(0, total=1615.50), "do not add up")
        self.assertRefused(changed(0, grand_total=1614.61), "do not add up")
        self.assertRefused(changed(0, net_total=1334.33), "do not add up")
        self.assertRefused(changed(0, number="F" * 33), "32 characters")
        with self.assertRaisesRegex(rules.VATRuleError, "VAT rate 15 %"):
            build(changed(0, rate="15"))

    def test_empty_period(self):
        with self.assertRaisesRegex(rules.VATRuleError, "no issued invoice"):
            build()

    def test_sample_file_is_current(self):
        if not os.path.exists(SAMPLE_FILE):
            self.skipTest("docs are not installed")
        with open(SAMPLE_FILE, "rb") as f:
            self.assertEqual(f.read(), file_of(SAMPLE) + b"\n")

    def test_matches_official_schema(self):
        if lxml_etree is None:
            self.skipTest("lxml is not installed")
        with tempfile.TemporaryDirectory() as folder:
            try:
                download_schemas(folder)
            except OSError as e:
                self.skipTest(f"the official schemas cannot be downloaded: {e}")
            schema = lxml_etree.XMLSchema(lxml_etree.parse(os.path.join(folder, "data.xsd")))
        every_type = [changed(0, supply_type=t, tax=0, grand_total=1334.34, total=1334.34)
                      for t in data_pack.VAT_CLASSIFICATION if t != rules.DOMESTIC]
        rounding_line = [changed(0, total=1614.56, grand_total=1614.56), changed(3, total=1000.01, grand_total=1000.01)]
        for invoices in (SAMPLE, every_type, rounding_line):
            schema.assertValid(lxml_etree.fromstring(file_of(invoices)))


def download_schemas(folder: str):
    """data.xsd and every schema it includes or imports."""
    queue, done = ["data.xsd"], set()
    while queue:
        name = queue.pop()
        if name in done:
            continue
        done.add(name)
        with urllib.request.urlopen(SCHEMAS + name, timeout=20) as response:
            content = response.read()
        with open(os.path.join(folder, name), "wb") as f:
            f.write(content)
        queue += [m.decode() for m in re.findall(rb'schemaLocation="([\w.-]+\.xsd)"', content)]
