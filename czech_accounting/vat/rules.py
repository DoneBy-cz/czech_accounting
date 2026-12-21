# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Pure Czech VAT rules (no Frappe): supply regimes, VAT return lines, VAT periods, symbols.

A regime is the invoice's ``cz_vat_supply_type`` read in the invoice's direction ("input" for
a Purchase Invoice, "output" for a Sales Invoice). Line numbers follow the instructions for the
DPHDP3 return form (template no. 22, valid from 2024-01-01). Rates are effective-dated (Act
349/2023): 21 % standard and 12 % reduced since 2024-01-01; any other rate is an error, never a
silent default.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

VAT_RATES_2024_01_01 = {21: "standard", 12: "reduced"}

INPUT, OUTPUT = "input", "output"

# Supply-type option strings; must match fixtures/custom_field_document.json.
DOMESTIC = "Domestic"
EU_ACQUISITION = "EU acquisition"
EU_SUPPLY = "EU supply"
EU_SERVICE = "EU service (§ 9/1)"
THIRD_COUNTRY_SERVICE = "Third-country service (§ 9/1)"
IMPORT = "Import (third country)"
EXPORT = "Export (third country)"
REVERSE_CHARGE = "Reverse charge (§ 92)"
EXEMPT_WITH_CREDIT = "Exempt with credit (§ 63)"
EXEMPT_WITHOUT_CREDIT = "Exempt without credit (§ 51)"
OUT_OF_SCOPE = "Out of scope"


class VATRuleError(ValueError):
    """The document breaks a VAT rule. ``template`` is an English, translatable message with
    ``{0}``-style placeholders; callers translate it with ``_(template).format(*args)``."""

    def __init__(self, template: str, *args):
        super().__init__(template.format(*args))
        self.template, self.args_ = template, args


@dataclass(frozen=True)
class Regime:
    supply_type: str
    direction: str
    # rate key -> return line for the base (and tax, when taxed); None = not in the return
    lines: dict[str, int] | None
    # rate key -> deduction line (input documents with VAT only)
    deduction: dict[str, int] | None
    self_assessed: bool = False  # the buyer assesses the tax: two tax rows, period fixed to the DUZP period
    taxed: bool = True  # False for supplies without VAT


INPUT_REGIMES = {
    DOMESTIC: Regime(DOMESTIC, INPUT, None, {"standard": 40, "reduced": 41}),
    EU_ACQUISITION: Regime(EU_ACQUISITION, INPUT, {"standard": 3, "reduced": 4}, {"standard": 43, "reduced": 44}, self_assessed=True),
    EU_SERVICE: Regime(EU_SERVICE, INPUT, {"standard": 5, "reduced": 6}, {"standard": 43, "reduced": 44}, self_assessed=True),
    THIRD_COUNTRY_SERVICE: Regime(THIRD_COUNTRY_SERVICE, INPUT, {"standard": 12, "reduced": 13}, {"standard": 43, "reduced": 44},
                                  self_assessed=True),
    REVERSE_CHARGE: Regime(REVERSE_CHARGE, INPUT, {"standard": 10, "reduced": 11}, {"standard": 43, "reduced": 44}, self_assessed=True),
    # Import VAT is assessed by customs on a separate document (lines 7/8/42, not supported yet); the supplier's invoice has none.
    IMPORT: Regime(IMPORT, INPUT, None, None, taxed=False),
    EXEMPT_WITHOUT_CREDIT: Regime(EXEMPT_WITHOUT_CREDIT, INPUT, None, None, taxed=False),
    OUT_OF_SCOPE: Regime(OUT_OF_SCOPE, INPUT, None, None, taxed=False),
}

OUTPUT_REGIMES = {
    DOMESTIC: Regime(DOMESTIC, OUTPUT, {"standard": 1, "reduced": 2}, None),
    EU_SUPPLY: Regime(EU_SUPPLY, OUTPUT, {"": 20}, None, taxed=False),
    EU_SERVICE: Regime(EU_SERVICE, OUTPUT, {"": 21}, None, taxed=False),
    EXPORT: Regime(EXPORT, OUTPUT, {"": 22}, None, taxed=False),
    REVERSE_CHARGE: Regime(REVERSE_CHARGE, OUTPUT, {"": 25}, None, taxed=False),
    EXEMPT_WITH_CREDIT: Regime(EXEMPT_WITH_CREDIT, OUTPUT, {"": 26}, None, taxed=False),
    EXEMPT_WITHOUT_CREDIT: Regime(EXEMPT_WITHOUT_CREDIT, OUTPUT, {"": 50}, None, taxed=False),
    OUT_OF_SCOPE: Regime(OUT_OF_SCOPE, OUTPUT, None, None, taxed=False),
}

REGIMES = {INPUT: INPUT_REGIMES, OUTPUT: OUTPUT_REGIMES}

# Lines whose tax adds up to the output tax (line 62).
OUTPUT_TAX_LINES = tuple(range(1, 14))


def rate_key(rate) -> str:
    try:
        return VAT_RATES_2024_01_01[int(Decimal(str(rate)))]
    except (KeyError, ArithmeticError, ValueError):
        raise VATRuleError("VAT rate {0} % is not valid; since 2024-01-01 the rates are 21 % (standard) and 12 % (reduced).", rate) from None


def regime(direction: str, supply_type: str) -> Regime:
    try:
        return REGIMES[direction][supply_type]
    except KeyError:
        kind = "a purchase" if direction == INPUT else "a sales"
        raise VATRuleError("VAT supply type '{0}' cannot be used on {1} invoice.", supply_type, kind) from None


def vat_period(day: date | str) -> str:
    """Monthly VAT period as YYYY-MM."""
    if isinstance(day, str):
        day = date.fromisoformat(day[:10])
    return f"{day.year:04d}-{day.month:02d}"


def earliest_period(direction: str, supply_type: str, duzp, received) -> str:
    """Earliest VAT period of a document.

    An input document with deductible VAT goes at the earliest to the period in which the tax
    document was received (§ 73(2) of the VAT Act), never before the DUZP period. Every other
    document is fixed to its DUZP period (self-assessment § 24 and § 92a, output supplies § 21).
    """
    duzp_period = vat_period(duzp)
    r = regime(direction, supply_type)
    if direction == INPUT and not r.self_assessed and r.taxed:
        return max(duzp_period, vat_period(received) if received else duzp_period)
    return duzp_period


def validate_period(direction: str, supply_type: str, period: str, duzp, received, is_return: bool = False) -> None:
    """Reject a VAT period the law does not allow for the document."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period or ""):
        raise VATRuleError("VAT period '{0}' must have the form YYYY-MM.", period)
    minimum = earliest_period(direction, supply_type, duzp, received)
    r = regime(direction, supply_type)
    if direction == INPUT and not r.self_assessed and r.taxed:
        if period < minimum:
            raise VATRuleError("VAT period {0} is earlier than the earliest deduction period {1} "
                               "(date of receipt or DUZP, § 73(2) of the VAT Act).", period, minimum)
        return
    if is_return:
        if period < minimum:
            raise VATRuleError("VAT period {0} of the credit note is earlier than its DUZP period {1}.", period, minimum)
        return
    if (r.taxed or r.lines is not None) and period != minimum:
        raise VATRuleError("This supply belongs to its DUZP period {0}, not {1}; a late declaration is a "
                           "supplementary return, not a moved period.", minimum, period)


def variable_symbol(text: str | None) -> str:
    """One form of the variable symbol for invoices, manual entry and bank statements: at most the
    last ten digits without leading zeros. Banks add and drop leading zeros, so symbols are only
    compared in this normalised form."""
    return re.sub(r"\D", "", text or "")[-10:].lstrip("0")


def document_hash(supplier: str, bill_no: str, bill_date, currency: str, grand_total) -> str:
    """Fingerprint of a received invoice without a file: supplier (tax ID if known), number, date,
    currency and total. Whitespace and letter case are normalised."""
    canonical = "|".join([
        re.sub(r"\s+", "", supplier or "").upper(),
        re.sub(r"\s+", "", bill_no or "").upper(),
        str(bill_date or "")[:10],
        (currency or "").upper(),
        f"{Decimal(str(grand_total)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}",
    ])
    return hashlib.sha256(canonical.encode()).hexdigest()


def round_czk(value) -> int:
    """A return cell in whole CZK, half away from zero."""
    return int(Decimal(str(value)).to_integral_value(rounding=ROUND_HALF_UP))


def expected_tax_rows(direction: str, supply_type: str, rate) -> list[dict]:
    """Effective tax rows a regime posts, by account number. Empty = no tax row with an amount.

    Input VAT is debited to 343.100 and output VAT credited to 343.200. A self-assessed purchase
    carries both: Add on 343.100 (deduction) and Deduct on 343.200 (tax due), which nets to zero
    in the invoice total.
    """
    r = regime(direction, supply_type)
    if not r.taxed:
        return []
    rate = float(rate)
    rate_key(rate)
    if direction == OUTPUT:
        return [{"account_number": "343.200", "charge_type": "On Net Total", "rate": rate}]
    rows = [{"account_number": "343.100", "charge_type": "On Net Total", "rate": rate, "add_deduct_tax": "Add", "category": "Total"}]
    if r.self_assessed:
        rows.append({"account_number": "343.200", "charge_type": "On Net Total", "rate": rate, "add_deduct_tax": "Deduct",
                     "category": "Total"})
    return rows
