# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""EPO XML for DPHDP3 and DPHKH1 (pure, no DB). Expected values are computed by hand; both files are
validated against the official XSDs in ``testdata/`` when lxml is installed."""
import os
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal as D

from czech_accounting import __version__
from czech_accounting.vat import epo, return_lines
from czech_accounting.vat import rules as r
from czech_accounting.vat.rules import VATRuleError

try:
    from lxml import etree as lxml_etree
except ImportError:
    lxml_etree = None

TESTDATA = os.path.join(os.path.dirname(__file__), "testdata")

HEADER = {
    "dic": "CZ27082440", "typ_ds": "P", "name": "Příklad Účetní s.r.o.", "street": "Na Florenci",
    "house_number": "2116", "orientation_number": "15", "city": "Praha", "pincode": "110 00",
    "country_name": "ČESKÁ REPUBLIKA", "email": "ucetni@example.cz", "phone": "+420 222 333 444",
    "tax_office": "451", "tax_office_branch": "2001", "nace": "620100", "signatory_first_name": "Jana",
    "signatory_last_name": "Nováková", "signatory_position": "jednatelka", "preparer_first_name": "Petr",
    "preparer_last_name": "Svoboda", "preparer_phone": "777888999",
}

DUZP = date(2026, 11, 15)


def doc(direction, supply_type, number, base, tax, gross=None, rate=21, party=None, code=None, is_return=False):
    base, tax = D(base), D(tax)
    return {"direction": direction, "supply_type": supply_type, "rate": rate, "base": base, "tax": tax,
            "gross": D(gross) if gross is not None else base + tax, "number": number, "duzp": DUZP,
            "party_tax_id": party, "reverse_charge_code": code, "is_return": is_return}


# A realistic November 2026.
DOCUMENTS = [
    doc(r.OUTPUT, r.DOMESTIC, "FV-2026-0101", "50000.00", "10500.00", party="CZ25596641"),
    doc(r.OUTPUT, r.DOMESTIC, "FV-2026-0102", "1000.00", "210.00"),  # retail, no tax ID
    doc(r.OUTPUT, r.DOMESTIC, "FV-2026-0103", "5000.00", "600.00", rate=12, party="CZ25596641"),  # payer, 5 600 incl. VAT
    # one invoice with two rates, 35 400 incl. VAT -> one A.4 row
    doc(r.OUTPUT, r.DOMESTIC, "FV-2026-0104", "20000.00", "4200.00", gross="35400.00", party="CZ25596641"),
    doc(r.OUTPUT, r.DOMESTIC, "FV-2026-0104", "10000.00", "1200.00", gross="35400.00", rate=12, party="CZ25596641"),
    doc(r.OUTPUT, r.DOMESTIC, "FV-2026-0105", "-12000.00", "-2520.00", party="CZ25596641", is_return=True),  # credit note
    doc(r.OUTPUT, r.REVERSE_CHARGE, "FV-2026-0106", "80000.00", "0", party="CZ 26185610", code="4"),
    doc(r.OUTPUT, r.EU_SERVICE, "FV-2026-0107", "15000.00", "0", party="DE811569869"),  # not in the KH
    doc(r.INPUT, r.DOMESTIC, "PF-778", "30000.00", "6300.00", party="CZ45274649"),
    doc(r.INPUT, r.DOMESTIC, "2026/55", "800.00", "168.00", party="CZ45274649"),
    doc(r.INPUT, r.DOMESTIC, "U-12", "300.00", "36.00", rate=12),
    doc(r.INPUT, r.EU_SERVICE, "5123456789", "2450.50", "514.61", party="IE6388047V"),
    doc(r.INPUT, r.THIRD_COUNTRY_SERVICE, "US-9", "1000.00", "210.00"),
    doc(r.INPUT, r.REVERSE_CHARGE, "SUB-2026-7", "40000.00", "8400.00", party="CZ26185610", code="4"),
]


def records(xml: bytes, form: str) -> list[tuple[str, dict]]:
    root = ET.fromstring(xml)
    return [(child.tag, dict(child.attrib)) for child in root.find(form)]


def first(xml: bytes, form: str, tag: str) -> dict:
    return next(attributes for name, attributes in records(xml, form) if name == tag)


class TestSplitStreet(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(epo.split_street("Na Florenci 2116/15"), ("Na Florenci", "2116", "15"))
        self.assertEqual(epo.split_street("Letenská 525/15a"), ("Letenská", "525", "15a"))
        self.assertEqual(epo.split_street("Salačova Lhota 32"), ("Salačova Lhota", "32", ""))
        self.assertEqual(epo.split_street("Hlavní"), ("Hlavní", "", ""))
        self.assertEqual(epo.split_street("  Dlouhá   7 "), ("Dlouhá", "7", ""))
        self.assertEqual(epo.split_street("Třída 28. října"), ("Třída 28. října", "", ""))


class TestControlStatement(unittest.TestCase):
    def setUp(self):
        self.sections = epo.classify_control_statement(DOCUMENTS)

    def test_a4_rows_above_limit_merged_by_evidence_number(self):
        self.assertEqual(self.sections["A4"], [
            {"dic_odb": "25596641", "c_evid_dd": "FV-2026-0101", "dppd": DUZP, "kod_rezim_pl": "0", "zdph_44": "N",
             "zakl_dane1": D("50000.00"), "dan1": D("10500.00")},
            {"dic_odb": "25596641", "c_evid_dd": "FV-2026-0104", "dppd": DUZP, "kod_rezim_pl": "0", "zdph_44": "N",
             "zakl_dane1": D("20000.00"), "dan1": D("4200.00"), "zakl_dane2": D("10000.00"), "dan2": D("1200.00")},
            {"dic_odb": "25596641", "c_evid_dd": "FV-2026-0105", "dppd": DUZP, "kod_rezim_pl": "0", "zdph_44": "N",
             "zakl_dane1": D("-12000.00"), "dan1": D("-2520.00")},
        ])

    def test_a5_small_and_retail_sales(self):
        self.assertEqual(self.sections["A5"], {"zakl_dane1": D("1000.00"), "dan1": D("210.00"),
                                               "zakl_dane2": D("5000.00"), "dan2": D("600.00")})

    def test_a1_reverse_charge_sale(self):
        self.assertEqual(self.sections["A1"], [{"dic_odb": "26185610", "c_evid_dd": "FV-2026-0106", "duzp": DUZP,
                                                "kod_pred_pl": "4", "zakl_dane1": D("80000.00")}])

    def test_a2_eu_and_third_country_services(self):
        self.assertEqual(self.sections["A2"], [
            {"k_stat": "IE", "vatid_dod": "6388047V", "c_evid_dd": "5123456789", "dppd": DUZP,
             "zakl_dane1": D("2450.50"), "dan1": D("514.61")},
            {"c_evid_dd": "US-9", "dppd": DUZP, "zakl_dane1": D("1000.00"), "dan1": D("210.00")},
        ])

    def test_b_sections(self):
        self.assertEqual(self.sections["B1"], [{"dic_dod": "26185610", "c_evid_dd": "SUB-2026-7", "duzp": DUZP,
                                                "kod_pred_pl": "4", "zakl_dane1": D("40000.00"), "dan1": D("8400.00")}])
        self.assertEqual(self.sections["B2"], [{"dic_dod": "45274649", "c_evid_dd": "PF-778", "dppd": DUZP, "pomer": "N",
                                                "zdph_44": "N", "zakl_dane1": D("30000.00"), "dan1": D("6300.00")}])
        self.assertEqual(self.sections["B3"], {"zakl_dane1": D("800.00"), "dan1": D("168.00"),
                                               "zakl_dane2": D("300.00"), "dan2": D("36.00")})

    def test_limit_is_strictly_above_10000_incl_vat(self):
        sections = epo.classify_control_statement([
            doc(r.INPUT, r.DOMESTIC, "A", "8264.46", "1735.54", party="CZ45274649"),  # exactly 10 000.00
            doc(r.INPUT, r.DOMESTIC, "B", "8264.47", "1735.54", party="CZ45274649"),  # 10 000.01
        ])
        self.assertEqual([row["c_evid_dd"] for row in sections["B2"]], ["B"])
        self.assertEqual(sections["B3"], {"zakl_dane1": D("8264.46"), "dan1": D("1735.54")})

    def test_credit_note_follows_the_original_document(self):
        credit_note = doc(r.OUTPUT, r.DOMESTIC, "DN-1", "-2000.00", "-420.00", party="CZ25596641", is_return=True)
        small_original = dict(credit_note, number="DN-2", limit_gross=D("9000.00"))
        sections = epo.classify_control_statement([dict(credit_note, limit_gross=D("24200.00")), small_original, credit_note])
        # Original above the limit -> A.4 although the credit note itself is small; otherwise A.5 by its own total.
        self.assertEqual([(row["c_evid_dd"], row["zakl_dane1"]) for row in sections["A4"]], [("DN-1", D("-2000.00"))])
        self.assertEqual(sections["A5"], {"zakl_dane1": D("-4000.00"), "dan1": D("-840.00")})

    def test_vetac_totals(self):
        xml = epo.build_dphkh1(HEADER, "2026-11", self.sections, date(2026, 12, 18))
        self.assertEqual(first(xml, "DPHKH1", "VetaC"), {
            "obrat23": "59000.00", "obrat5": "15000.00", "pln23": "30800.00", "pln5": "300.00",
            "pln_rez_pren": "80000.00", "rez_pren23": "40000.00", "celk_zd_a2": "3450.50"})

    def test_xml_records(self):
        xml = epo.build_dphkh1(HEADER, "2026-11", self.sections, date(2026, 12, 18))
        self.assertTrue(xml.startswith(b"<?xml version='1.0' encoding='utf-8'?>"))
        root = ET.fromstring(xml)
        self.assertEqual(root.attrib, {"nazevSW": "czech_accounting", "verzeSW": __version__})
        self.assertEqual(root.find("DPHKH1").attrib, {"verzePis": "03.01"})
        self.assertEqual([tag for tag, _ in records(xml, "DPHKH1")],
                         ["VetaD", "VetaP", "VetaA1", "VetaA2", "VetaA2", "VetaA4", "VetaA4", "VetaA4", "VetaA5",
                          "VetaB1", "VetaB2", "VetaB3", "VetaC"])
        self.assertEqual(first(xml, "DPHKH1", "VetaD"), {"dokument": "KH1", "k_uladis": "DPH", "rok": "2026", "mesic": "11",
                                                         "d_poddp": "18.12.2026", "khdph_forma": "B"})
        a4 = [a for tag, a in records(xml, "DPHKH1") if tag == "VetaA4"]
        self.assertEqual(a4[1], {"dic_odb": "25596641", "c_evid_dd": "FV-2026-0104", "dppd": "15.11.2026",
                                 "kod_rezim_pl": "0", "zdph_44": "N", "zakl_dane1": "20000.00", "dan1": "4200.00",
                                 "zakl_dane2": "10000.00", "dan2": "1200.00"})
        self.assertEqual(a4[2]["zakl_dane1"], "-12000.00")
        self.assertEqual(first(xml, "DPHKH1", "VetaA1"), {"dic_odb": "26185610", "c_evid_dd": "FV-2026-0106",
                                                          "duzp": "15.11.2026", "kod_pred_pl": "4", "zakl_dane1": "80000.00"})
        self.assertEqual(first(xml, "DPHKH1", "VetaB2"), {"dic_dod": "45274649", "c_evid_dd": "PF-778", "dppd": "15.11.2026",
                                                          "pomer": "N", "zdph_44": "N", "zakl_dane1": "30000.00",
                                                          "dan1": "6300.00"})

    def test_reverse_charge_without_code_is_rejected(self):
        with self.assertRaises(VATRuleError):
            epo.classify_control_statement([doc(r.INPUT, r.REVERSE_CHARGE, "X", "100", "21", party="CZ26185610")])
        with self.assertRaises(VATRuleError):
            epo.classify_control_statement([doc(r.OUTPUT, r.REVERSE_CHARGE, "X", "100", "0", party="CZ26185610")])

    def test_reverse_charge_needs_czech_tax_id(self):
        with self.assertRaises(VATRuleError):
            epo.classify_control_statement([doc(r.INPUT, r.REVERSE_CHARGE, "X", "100", "21", code="4")])

    def test_unknown_form_is_rejected(self):
        with self.assertRaises(VATRuleError):
            epo.build_dphkh1(HEADER, "2026-11", self.sections, date(2026, 12, 18), form="D")


class TestReturn(unittest.TestCase):
    def setUp(self):
        self.vat_return = return_lines.build(DOCUMENTS)
        self.xml = epo.build_dphdp3(HEADER, "2026-11", self.vat_return, date(2026, 12, 18))

    def test_records(self):
        self.assertEqual(ET.fromstring(self.xml).find("DPHDP3").attrib, {"verzePis": "03.01"})
        self.assertEqual([tag for tag, _ in records(self.xml, "DPHDP3")],
                         ["VetaD", "VetaP", "Veta1", "Veta2", "Veta4", "Veta6"])
        self.assertEqual(first(self.xml, "DPHDP3", "VetaD"), {
            "dokument": "DP3", "k_uladis": "DPH", "typ_platce": "P", "dapdph_forma": "B", "rok": "2026", "mesic": "11",
            "d_poddp": "18.12.2026", "c_okec": "620100", "trans": "A"})

    def test_lines(self):
        self.assertEqual(first(self.xml, "DPHDP3", "Veta1"), {
            "obrat23": "59000", "dan23": "12390", "obrat5": "15000", "dan5": "1800", "p_sl23_e": "2451",
            "dan_psl23_e": "515", "rez_pren23": "40000", "dan_rpren23": "8400", "p_sl23_z": "1000", "dan_psl23_z": "210"})
        self.assertEqual(first(self.xml, "DPHDP3", "Veta2"), {"pln_sluzby": "15000", "pln_rez_pren": "80000"})
        self.assertEqual(first(self.xml, "DPHDP3", "Veta4"), {
            "pln23": "30800", "odp_tuz23_nar": "6468", "pln5": "300", "odp_tuz5_nar": "36", "nar_zdp23": "43451",
            "od_zdp23": "9125", "odp_sum_nar": "15629"})
        self.assertEqual(first(self.xml, "DPHDP3", "Veta6"), {"dan_zocelk": "23315", "odp_zocelk": "15629", "dano_da": "7686"})

    def test_header(self):
        self.assertEqual(first(self.xml, "DPHDP3", "VetaP"), {
            "c_ufo": "451", "c_pracufo": "2001", "dic": "27082440", "typ_ds": "P", "zkrobchjm": "Příklad Účetní s.r.o.",
            "ulice": "Na Florenci", "c_pop": "2116", "c_orient": "15", "naz_obce": "Praha", "psc": "11000",
            "stat": "ČESKÁ REPUBLIKA", "email": "ucetni@example.cz", "c_telef": "+420222333444", "opr_jmeno": "Jana",
            "opr_prijmeni": "Nováková", "opr_postaveni": "jednatelka", "sest_jmeno": "Petr", "sest_prijmeni": "Svoboda",
            "sest_telef": "777888999"})

    def test_empty_month_has_no_transactions(self):
        xml = epo.build_dphdp3(HEADER, "2026-11", return_lines.build([]), date(2026, 12, 18), form="O")
        self.assertEqual(first(xml, "DPHDP3", "VetaD")["trans"], "N")
        self.assertEqual(first(xml, "DPHDP3", "VetaD")["dapdph_forma"], "O")
        self.assertEqual([tag for tag, _ in records(xml, "DPHDP3")], ["VetaD", "VetaP"])

    def test_excess_deduction(self):
        vat_return = return_lines.build([doc(r.INPUT, r.DOMESTIC, "PF-1", "10000", "2100")])
        self.assertEqual(first(epo.build_dphdp3(HEADER, "2026-11", vat_return, date(2026, 12, 18)), "DPHDP3", "Veta6"),
                         {"odp_zocelk": "2100", "dano_no": "2100"})


class TestHeader(unittest.TestCase):
    def build(self, **changes):
        return first(epo.build_dphdp3({**HEADER, **changes}, "2026-11", return_lines.build([]), date(2026, 12, 18)),
                     "DPHDP3", "VetaP")

    def test_free_text_is_truncated(self):
        self.assertEqual(self.build(street="Ulice " + "x" * 50)["ulice"], ("Ulice " + "x" * 50)[:38])

    def test_format_fields_are_rejected(self):
        for changes in ({"dic": "CZ1234"}, {"dic": "SK2020202020"}, {"pincode": "1100"}, {"tax_office": "45"},
                        {"tax_office_branch": "20"}, {"house_number": "12a"}, {"orientation_number": "12345"},
                        {"typ_ds": "X"}, {"signatory_position": ""}, {"phone": "+420 222 333 444 555"}):
            with self.subTest(changes=changes), self.assertRaises(VATRuleError):
                self.build(**changes)

    def test_natural_person(self):
        attributes = self.build(typ_ds="F", name="", first_name="Jan", last_name="Novák", signatory_first_name="",
                                signatory_last_name="", signatory_position="")
        self.assertEqual((attributes["typ_ds"], attributes["jmeno"], attributes["prijmeni"]), ("F", "Jan", "Novák"))
        self.assertNotIn("zkrobchjm", attributes)


@unittest.skipUnless(lxml_etree, "lxml is not installed")
class TestSchemas(unittest.TestCase):
    def assert_valid(self, xml: bytes, schema_file: str):
        schema = lxml_etree.XMLSchema(lxml_etree.parse(os.path.join(TESTDATA, schema_file)))
        document = lxml_etree.fromstring(xml)
        self.assertTrue(schema.validate(document), schema.error_log)

    def test_dphdp3_is_valid(self):
        self.assert_valid(epo.build_dphdp3(HEADER, "2026-11", return_lines.build(DOCUMENTS), date(2026, 12, 18)),
                          "dphdp3_epo2.xsd")

    def test_empty_dphdp3_is_valid(self):
        self.assert_valid(epo.build_dphdp3(HEADER, "2026-11", return_lines.build([]), date(2026, 12, 18)), "dphdp3_epo2.xsd")

    def test_dphkh1_is_valid(self):
        sections = epo.classify_control_statement(DOCUMENTS)
        self.assert_valid(epo.build_dphkh1(HEADER, "2026-11", sections, date(2026, 12, 18)), "dphkh1_epo2.xsd")

    def test_natural_person_dphkh1_is_valid(self):
        header = {**HEADER, "typ_ds": "F", "name": "", "first_name": "Jan", "last_name": "Novák"}
        sections = epo.classify_control_statement(DOCUMENTS[:2])
        self.assert_valid(epo.build_dphkh1(header, "2027-01", sections, date(2027, 2, 20), form="N"), "dphkh1_epo2.xsd")

    def test_schema_rejects_broken_file(self):
        # Guard that validation really runs: a missing required attribute must fail.
        root = ET.fromstring(epo.build_dphkh1(HEADER, "2026-11", epo.classify_control_statement(DOCUMENTS), date(2026, 12, 18)))
        del root.find("DPHKH1/VetaA4").attrib["zdph_44"]
        schema = lxml_etree.XMLSchema(lxml_etree.parse(os.path.join(TESTDATA, "dphkh1_epo2.xsd")))
        self.assertFalse(schema.validate(lxml_etree.fromstring(ET.tostring(root))))


if __name__ == "__main__":
    unittest.main()
