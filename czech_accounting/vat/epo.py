# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""XML files for the Czech tax portal (EPO): VAT return DPHDP3 and VAT control statement DPHKH1.

Pure standard library (no Frappe). Structures follow the official XSDs ``dphdp3_epo2.xsd`` and
``dphkh1_epo2.xsd`` (copies in ``testdata/``) and the structure descriptions on
adisspr.mfcr.cz (DPHDP3 version 03.01.04 of 2026-08-11, DPHKH1 version 03.01.17 of 2026-11-20).

The return takes whole CZK cells from ``return_lines.build``; the control statement takes
amounts in CZK with hellers, unrounded. Credit notes carry negative amounts.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date
from decimal import Decimal

from czech_accounting import __version__
from czech_accounting.vat import rules
from czech_accounting.vat.rules import VATRuleError

# ``verzePis`` is the structure version "which the file was created by" (PodatelnaEPO.pdf, section on
# the XML format: ``<DADPIS verzePis="01.01">``). The portal writes the major.minor part of the
# structure version shown on the structure description page: 03.01.04 -> "03.01", 03.01.17 -> "03.01".
STRUCTURE_VERSIONS = {"DPHDP3": "03.01", "DPHKH1": "03.01"}
SOFTWARE_NAME = "czech_accounting"

# A document to one VAT payer with a total above this amount incl. VAT is reported row by row
# (A.4, B.2); smaller ones in one sum (A.5, B.3). § 101d of the VAT Act, instructions to DPHKH1.
CONTROL_STATEMENT_LIMIT = Decimal(10000)

# Prefixes of EU VAT IDs (Greece uses EL, Northern Ireland XI for goods).
EU_VAT_PREFIXES = frozenset("AT BE BG CY CZ DE DK EE EL ES FI FR HR HU IE IT LT LU LV MT NL PL PT RO SE SI SK XI".split())

RETURN_FORMS = ("B", "O", "D", "E")  # řádné, řádné/opravné, dodatečné, dodatečné/opravné
CONTROL_STATEMENT_FORMS = ("B", "O", "N", "E")  # řádné, řádné/opravné, následné, následné/opravné

# DPHDP3: return line -> (base attribute, tax attribute) in the record it belongs to.
RETURN_LINE_ATTRIBUTES = {
    "Veta1": {1: ("obrat23", "dan23"), 2: ("obrat5", "dan5"), 3: ("p_zb23", "dan_pzb23"), 4: ("p_zb5", "dan_pzb5"),
              5: ("p_sl23_e", "dan_psl23_e"), 6: ("p_sl5_e", "dan_psl5_e"), 10: ("rez_pren23", "dan_rpren23"),
              11: ("rez_pren5", "dan_rpren5"), 12: ("p_sl23_z", "dan_psl23_z"), 13: ("p_sl5_z", "dan_psl5_z")},
    "Veta2": {20: ("dod_zb", None), 21: ("pln_sluzby", None), 22: ("pln_vyvoz", None), 25: ("pln_rez_pren", None),
              26: ("pln_ost", None)},
    # Deductions are reported in the "v plné výši" (full) column.
    "Veta4": {40: ("pln23", "odp_tuz23_nar"), 41: ("pln5", "odp_tuz5_nar"), 43: ("nar_zdp23", "od_zdp23"),
              44: ("nar_zdp5", "od_zdp5")},
    "Veta5": {50: ("plnosv_kf", None)},
}
RETURN_TOTAL_ATTRIBUTES = {"Veta4": {46: "odp_sum_nar"},
                           "Veta6": {62: "dan_zocelk", 63: "odp_zocelk", 64: "dano_da", 65: "dano_no"}}

# DPHKH1 sections in XSD order.
ROW_SECTIONS = ("A1", "A2", "A4", "B1", "B2")
SUM_SECTIONS = ("A5", "B3")
SECTION_ORDER = ("A1", "A2", "A4", "A5", "B1", "B2", "B3")
RATE_SUFFIX = {"standard": "1", "reduced": "2"}
ZERO = Decimal(0)


def split_street(address_line: str) -> tuple[str, str, str]:
    """'Na Florenci 2116/15' -> ('Na Florenci', '2116', '15'); 'Hlavní' -> ('Hlavní', '', '');
    '32' (village without streets) -> ('', '32', '').

    The trailing token is the house number (číslo popisné), optionally followed by '/' and the
    orientation number (číslo orientační, may end with a letter). A trailing token that is not a
    number stays part of the street name.
    """
    line = re.sub(r"\s+", " ", (address_line or "").strip())
    match = re.fullmatch(r"(.*?)\s*(?:č\.\s*p\.\s*)?(\d+)(?:\s*/\s*(\d+[a-zA-Z]?))?", line)
    if not match:
        return line, "", ""
    return match.group(1).rstrip(","), match.group(2), match.group(3) or ""


def _czech_tax_id(value: str | None, field: str) -> str:
    """Numeric part of a Czech tax ID ('CZ12345678' -> '12345678')."""
    text = re.sub(r"\s+", "", value or "").upper()
    if text.startswith("CZ"):
        text = text[2:]
    if not re.fullmatch(r"\d{8,10}", text):
        raise VATRuleError("{0} '{1}' is not a Czech tax ID (CZ followed by 8 to 10 digits).", field, value)
    return text


def _date(value) -> str:
    if isinstance(value, str):
        value = date.fromisoformat(value[:10])
    return value.strftime("%d.%m.%Y")


def _amount(value) -> str:
    """Control statement amount: CZK with two decimals, not rounded to whole CZK."""
    return f"{Decimal(str(value)).quantize(Decimal('0.01')):f}"


def _period(period: str) -> tuple[str, str]:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period or ""):
        raise VATRuleError("VAT period '{0}' must have the form YYYY-MM.", period)
    return period[:4], str(int(period[5:]))


def _header_attributes(header: dict) -> dict:
    """VetaP attributes from the company header; empty values are left out."""

    def text(key: str, limit: int) -> str:
        return re.sub(r"\s+", " ", str(header.get(key) or "").strip())[:limit]

    def digits(key: str, length: int, label: str, required: bool = False, exact: bool = True) -> str:
        value = re.sub(r"\s+", "", str(header.get(key) or ""))
        if not value and not required:
            return ""
        pattern = rf"\d{{{length}}}" if exact else rf"\d{{1,{length}}}"
        if not re.fullmatch(pattern, value):
            size = f"{length} digits" if exact else f"at most {length} digits"
            raise VATRuleError("{0} '{1}' must have {2}.", label, header.get(key), size)
        return value

    def phone(key: str) -> str:
        value = re.sub(r"[\s-]", "", str(header.get(key) or ""))
        if len(value) > 14:
            raise VATRuleError("Phone number '{0}' has more than 14 characters.", header.get(key))
        return value

    subject_type = header.get("typ_ds")
    if subject_type not in ("P", "F"):
        raise VATRuleError("Taxpayer type '{0}' must be P (legal person) or F (natural person).", subject_type)
    orientation = text("orientation_number", 50)
    if len(orientation) > 4:
        raise VATRuleError("Orientation number '{0}' has more than 4 characters.", orientation)
    attributes = {
        "c_ufo": digits("tax_office", 3, "Tax office code", required=True),
        "c_pracufo": digits("tax_office_branch", 4, "Tax office branch code"),
        "dic": _czech_tax_id(header.get("dic"), "Company tax ID"),
        "typ_ds": subject_type,
    }
    if subject_type == "P":
        if not text("name", 255):
            raise VATRuleError("The company name is required for a legal person.")
        if not (text("signatory_first_name", 20) and text("signatory_last_name", 36) and text("signatory_position", 40)):
            raise VATRuleError("A legal person needs the first name, last name and position of the person authorised to sign.")
        attributes["zkrobchjm"] = text("name", 255)
    else:
        if not text("last_name", 36):
            raise VATRuleError("The last name is required for a natural person.")
        attributes["jmeno"] = text("first_name", 30)
        attributes["prijmeni"] = text("last_name", 36)
    attributes.update({
        "ulice": text("street", 38),
        "c_pop": digits("house_number", 6, "House number", exact=False),
        "c_orient": orientation,
        "naz_obce": text("city", 48),
        "psc": digits("pincode", 5, "Postal code"),
        "stat": text("country_name", 25),
        "email": text("email", 255),
        "c_telef": phone("phone"),
        "opr_jmeno": text("signatory_first_name", 20),
        "opr_prijmeni": text("signatory_last_name", 36),
        "opr_postaveni": text("signatory_position", 40),
        "sest_jmeno": text("preparer_first_name", 20),
        "sest_prijmeni": text("preparer_last_name", 36),
        "sest_telef": phone("preparer_phone"),
    })
    return {k: v for k, v in attributes.items() if v}


def _document(form: str, record: dict, header: dict) -> tuple[ET.Element, ET.Element]:
    root = ET.Element("Pisemnost", {"nazevSW": SOFTWARE_NAME, "verzeSW": __version__})
    body = ET.SubElement(root, form, {"verzePis": STRUCTURE_VERSIONS[form]})
    ET.SubElement(body, "VetaD", record)
    ET.SubElement(body, "VetaP", header)
    return root, body


def _serialize(root) -> bytes:
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def build_dphdp3(header: dict, period: str, vat_return: dict, filing_date, form: str = "B") -> bytes:
    """DPHDP3 XML (UTF-8) for a monthly payer from the result of ``return_lines.build``."""
    if form not in RETURN_FORMS:
        raise VATRuleError("Return type '{0}' must be one of B, O, D, E.", form)
    year, month = _period(period)
    lines, totals = vat_return["lines"], vat_return["totals"]
    record = {"dokument": "DP3", "k_uladis": "DPH", "typ_platce": "P", "dapdph_forma": form, "rok": year,
              "mesic": month, "d_poddp": _date(filing_date)}
    nace = re.sub(r"[\s.]", "", str(header.get("nace") or ""))
    if nace:
        if not re.fullmatch(r"\d{1,6}", nace):
            raise VATRuleError("Economic activity code (CZ-NACE) '{0}' must have at most 6 digits.", header.get("nace"))
        record["c_okec"] = nace
    record["trans"] = "A" if any(c["base_czk"] or c["tax_czk"] for c in lines.values()) else "N"
    root, body = _document("DPHDP3", record, _header_attributes(header))
    for name in ("Veta1", "Veta2", "Veta4", "Veta5", "Veta6"):
        attributes = {}
        for line, (base_name, tax_name) in RETURN_LINE_ATTRIBUTES.get(name, {}).items():
            cell = lines.get(line)
            if not cell:
                continue
            if cell["base_czk"]:
                attributes[base_name] = str(cell["base_czk"])
            if tax_name and cell["tax_czk"]:
                attributes[tax_name] = str(cell["tax_czk"])
        for line, attribute in RETURN_TOTAL_ATTRIBUTES.get(name, {}).items():
            if totals.get(line):
                attributes[attribute] = str(totals[line])
        if attributes:
            ET.SubElement(body, name, attributes)
    return _serialize(root)


def _eu_vat_id(party_tax_id: str | None) -> tuple[str, str]:
    """('DE', '123456789') for an EU VAT ID; ('', '') when unknown or outside the EU."""
    text = re.sub(r"[\s.-]", "", party_tax_id or "").upper()
    if len(text) > 2 and text[:2] in EU_VAT_PREFIXES:
        if len(text) > 14:
            raise VATRuleError("VAT ID '{0}' is longer than 12 characters after the country code.", party_tax_id)
        return text[:2], text[2:]
    return "", ""


def _is_czech_payer(party_tax_id: str | None) -> bool:
    return re.sub(r"\s+", "", party_tax_id or "").upper().startswith("CZ")


def classify_control_statement(documents: list[dict]) -> dict:
    """Sort documents into DPHKH1 sections.

    Returns ``{"A1": [row], "A2": [...], "A4": [...], "B1": [...], "B2": [...], "A5": {sums},
    "B3": {sums}}``; a row maps XML attribute names to values (Decimal amounts, date objects).
    Rows with the same evidence number (and the same party and date or code) are merged into one.

    The 10 000 CZK limit is judged by ``limit_gross`` when given, else by ``gross``: a corrective
    document (credit note) is reported in the same section as the original document (GFŘ guidance to
    the control statement), so the caller passes the original's total incl. VAT there.
    """
    rows: dict[str, dict[tuple, dict]] = {s: {} for s in ROW_SECTIONS}
    sums: dict[str, dict[str, Decimal]] = {s: defaultdict(Decimal) for s in SUM_SECTIONS}

    def add(section: str, key: tuple, fixed: dict, amounts: dict):
        row = rows[section].setdefault(key, dict(fixed))
        for name, value in amounts.items():
            row[name] = row.get(name, ZERO) + value

    def require_code(d: dict) -> str:
        code = (d.get("reverse_charge_code") or "").strip()
        if not code:
            raise VATRuleError("Document {0} is a reverse charge supply (§ 92a) without the code of the subject of supply.", d["number"])
        return code

    for d in documents:
        direction, supply_type = d["direction"], d["supply_type"]
        base, tax = Decimal(str(d["base"])), Decimal(str(d["tax"]))
        number, day = str(d["number"]), d["duzp"]
        if isinstance(day, str):
            day = date.fromisoformat(day[:10])
        r = rules.regime(direction, supply_type)
        above_limit = abs(Decimal(str(d.get("limit_gross", d["gross"])))) > CONTROL_STATEMENT_LIMIT
        if r.taxed:
            suffix = RATE_SUFFIX[rules.rate_key(d["rate"])]
            by_rate = {f"zakl_dane{suffix}": base, f"dan{suffix}": tax}
        if direction == rules.OUTPUT and supply_type == rules.DOMESTIC:
            if _is_czech_payer(d.get("party_tax_id")) and above_limit:
                dic = _czech_tax_id(d["party_tax_id"], "Customer tax ID")
                add("A4", (dic, number, day), {"dic_odb": dic, "c_evid_dd": number, "dppd": day, "kod_rezim_pl": "0",
                                               "zdph_44": "N"}, by_rate)
            else:
                for name, value in by_rate.items():
                    sums["A5"][name] += value
        elif direction == rules.OUTPUT and supply_type == rules.REVERSE_CHARGE:
            dic = _czech_tax_id(d.get("party_tax_id"), "Customer tax ID")
            code = require_code(d)
            add("A1", (dic, number, code), {"dic_odb": dic, "c_evid_dd": number, "duzp": day, "kod_pred_pl": code},
                {"zakl_dane1": base})
        elif direction == rules.INPUT and supply_type in (rules.EU_ACQUISITION, rules.EU_SERVICE, rules.THIRD_COUNTRY_SERVICE):
            country, vat_id = _eu_vat_id(d.get("party_tax_id"))
            fixed = {"k_stat": country, "vatid_dod": vat_id, "c_evid_dd": number, "dppd": day}
            add("A2", (country, vat_id, number, day), {k: v for k, v in fixed.items() if v}, by_rate)
        elif direction == rules.INPUT and supply_type == rules.REVERSE_CHARGE:
            dic = _czech_tax_id(d.get("party_tax_id"), "Supplier tax ID")
            code = require_code(d)
            add("B1", (dic, number, code), {"dic_dod": dic, "c_evid_dd": number, "duzp": day, "kod_pred_pl": code}, by_rate)
        elif direction == rules.INPUT and supply_type == rules.DOMESTIC:
            if _is_czech_payer(d.get("party_tax_id")) and above_limit:
                dic = _czech_tax_id(d["party_tax_id"], "Supplier tax ID")
                add("B2", (dic, number, day), {"dic_dod": dic, "c_evid_dd": number, "dppd": day, "pomer": "N",
                                               "zdph_44": "N"}, by_rate)
            else:
                for name, value in by_rate.items():
                    sums["B3"][name] += value
        # EU supplies and services supplied, exports, exempt, imported and out-of-scope supplies are not in the KH.
    sections = {s: list(rows[s].values()) for s in ROW_SECTIONS}
    sections.update({s: dict(sums[s]) for s in SUM_SECTIONS})
    return sections


def control_statement_totals(sections: dict) -> dict:
    """VetaC: base totals that tie the control statement to the return."""

    def total(section_names, attribute):
        value = ZERO
        for name in section_names:
            section = sections.get(name) or ()
            for row in ([section] if isinstance(section, dict) else section):
                value += row.get(attribute, ZERO)
        return value

    return {
        "obrat23": total(("A4", "A5"), "zakl_dane1"),
        "obrat5": total(("A4", "A5"), "zakl_dane2"),
        "pln23": total(("B2", "B3"), "zakl_dane1"),
        "pln5": total(("B2", "B3"), "zakl_dane2"),
        "pln_rez_pren": total(("A1",), "zakl_dane1"),
        "rez_pren23": total(("B1",), "zakl_dane1"),
        "rez_pren5": total(("B1",), "zakl_dane2"),
        "celk_zd_a2": total(("A2",), "zakl_dane1") + total(("A2",), "zakl_dane2"),
    }


def _row_attributes(row: dict, always: tuple = ()) -> dict:
    """XML attributes of a row: dates formatted, amounts with two decimals, zero amounts left out."""
    out = {}
    for name, value in row.items():
        if isinstance(value, date):
            out[name] = _date(value)
        elif isinstance(value, Decimal):
            if value or name in always:
                out[name] = _amount(value)
        elif value:
            out[name] = str(value)
    return out


def build_dphkh1(header: dict, period: str, sections: dict, filing_date, form: str = "B") -> bytes:
    """DPHKH1 XML (UTF-8) for a monthly payer from ``classify_control_statement``."""
    if form not in CONTROL_STATEMENT_FORMS:
        raise VATRuleError("Control statement type '{0}' must be one of B, O, N, E.", form)
    year, month = _period(period)
    record = {"dokument": "KH1", "k_uladis": "DPH", "rok": year, "mesic": month, "d_poddp": _date(filing_date),
              "khdph_forma": form}
    root, body = _document("DPHKH1", record, _header_attributes(header))
    for name in SECTION_ORDER:
        section = sections.get(name)
        if not section:
            continue
        if name in SUM_SECTIONS:
            attributes = _row_attributes(section)
            if attributes:
                ET.SubElement(body, f"Veta{name}", attributes)
            continue
        for row in section:
            # zakl_dane1 is required in A.1 even when a merged row nets to zero.
            ET.SubElement(body, f"Veta{name}", _row_attributes(row, always=("zakl_dane1",) if name == "A1" else ()))
    totals = _row_attributes(control_statement_totals(sections))
    if totals:
        ET.SubElement(body, "VetaC", totals)
    return _serialize(root)
