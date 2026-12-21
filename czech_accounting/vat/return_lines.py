# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""DPHDP3 return lines from aggregated invoices (pure, no Frappe).

Input: documents with amounts in CZK (credit notes negative, as ERPNext stores them). Each cell
is returned exactly (in hellers) and in whole CZK as the form reports it; totals of lines 46,
62, 63, 64 and 65 are summed from whole-CZK cells. Unsupported lines are always zero and the
result says so.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from czech_accounting.vat import rules

# Official Czech line labels of the DPHDP3 form (statutory names).
LINE_LABELS = {
    1: "Dodání zboží nebo poskytnutí služby s místem plnění v tuzemsku, základní sazba",
    2: "Dodání zboží nebo poskytnutí služby s místem plnění v tuzemsku, snížená sazba",
    3: "Pořízení zboží z jiného členského státu, základní sazba",
    4: "Pořízení zboží z jiného členského státu, snížená sazba",
    5: "Přijetí služby s místem plnění dle § 9 odst. 1 od osoby registrované v jiném členském státě, základní sazba",
    6: "Přijetí služby s místem plnění dle § 9 odst. 1 od osoby registrované v jiném členském státě, snížená sazba",
    10: "Přenesení daňové povinnosti § 92a, odběratel, základní sazba",
    11: "Přenesení daňové povinnosti § 92a, odběratel, snížená sazba",
    12: "Ostatní plnění s povinností přiznat daň (služba ze třetí země), základní sazba",
    13: "Ostatní plnění s povinností přiznat daň (služba ze třetí země), snížená sazba",
    20: "Dodání zboží do jiného členského státu",
    21: "Poskytnutí služby s místem plnění v jiném členském státě (§ 102 odst. 1 písm. d)",
    22: "Vývoz zboží",
    25: "Přenesení daňové povinnosti § 92a, dodavatel",
    26: "Ostatní uskutečněná plnění s nárokem na odpočet",
    40: "Odpočet z přijatých zdanitelných plnění od plátců, základní sazba",
    41: "Odpočet z přijatých zdanitelných plnění od plátců, snížená sazba",
    43: "Odpočet z plnění s povinností přiznat daň (řádky 3 až 13), základní sazba",
    44: "Odpočet z plnění s povinností přiznat daň (řádky 3 až 13), snížená sazba",
    50: "Osvobozená plnění bez nároku na odpočet",
}
TOTAL_LABELS = {46: "Odpočet daně celkem", 62: "Daň na výstupu celkem", 63: "Odpočet daně celkem",
                64: "Vlastní daň", 65: "Nadměrný odpočet"}
UNSUPPORTED_LINES = (7, 8, 42, 47, 52, 53, 60, 61)
ZERO = Decimal(0)


def document_lines(direction: str, supply_type: str, rate, base, tax) -> list[tuple[int, Decimal, Decimal]]:
    """(line, base, tax) for one document."""
    r = rules.regime(direction, supply_type)
    base, tax = Decimal(str(base)), Decimal(str(tax))
    if not r.taxed and tax != 0:
        raise rules.VATRuleError("VAT supply type '{0}' carries no VAT, but the document has VAT.", supply_type)
    if r.lines is None and r.deduction is None:
        return []
    key = rules.rate_key(rate) if r.taxed else ""
    out = []
    if r.lines is not None:
        out.append((r.lines[key], base, tax))
    if r.deduction is not None:
        out.append((r.deduction[key], base, tax))
    return out


def build(documents: list[dict]) -> dict:
    """documents: dicts with direction, supply_type, rate, base, tax.

    Returns ``{"lines": {number: {...}}, "totals": {...}, "unsupported": (...)}``.
    """
    cells: dict[int, dict] = defaultdict(lambda: {"base": ZERO, "tax": ZERO, "count": 0})
    for d in documents:
        for line, base, tax in document_lines(d["direction"], d["supply_type"], d.get("rate"), d["base"], d["tax"]):
            cell = cells[line]
            cell["base"] += base
            cell["tax"] += tax
            cell["count"] += 1
    lines = {}
    for number in sorted(cells):
        c = cells[number]
        lines[number] = {"base": c["base"], "tax": c["tax"], "count": c["count"],
                         "base_czk": rules.round_czk(c["base"]), "tax_czk": rules.round_czk(c["tax"])}
    # The deduction from self-assessed tax (lines 43, 44) mirrors the self-assessment lines and is the
    # sum of their already rounded cells; summing hellers could differ by 1 CZK. This is the convention
    # for a full deduction; the DPHDP3 instructions do not spell it out.
    sources: dict[int, set[int]] = defaultdict(set)
    for r in rules.INPUT_REGIMES.values():
        if r.self_assessed:
            for key, deduction in r.deduction.items():
                sources[deduction].add(r.lines[key])
    for deduction, source in sources.items():
        if deduction in lines:
            lines[deduction]["base_czk"] = sum(lines[c]["base_czk"] for c in source if c in lines)
            lines[deduction]["tax_czk"] = sum(lines[c]["tax_czk"] for c in source if c in lines)
    output_tax = sum(lines[c]["tax_czk"] for c in lines if c in rules.OUTPUT_TAX_LINES)
    deduction_total = sum(lines[c]["tax_czk"] for c in lines if 40 <= c <= 45)
    totals = {46: deduction_total, 62: output_tax, 63: deduction_total,
              64: max(output_tax - deduction_total, 0), 65: max(deduction_total - output_tax, 0)}
    return {"lines": lines, "totals": totals, "unsupported": UNSUPPORTED_LINES}
