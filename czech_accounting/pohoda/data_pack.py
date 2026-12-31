# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Pohoda XML (Stormware ``dataPack`` 2.0) with issued invoices and credit notes. Pure module, no Frappe.

Built from the official schemas (https://www.stormware.cz/pohoda/xml/seznamschemat/); the choices that are not
obvious from them are explained in ``docs/guides/pohoda-export.md``.

An invoice is a dict: ``number, is_return, original_number, original_variable_symbol, variable_symbol, issue_date,
duzp, vat_date, due_date, supply_type, rate, currency, conversion_rate, partner, items, net_total, tax, grand_total,
total`` (``total`` is the grand total after rounding). Amounts are in the invoice currency; those of a credit note are
negative. An item has ``text, qty, unit, amount`` (net of all discounts), the partner ``company, street, city, zip,
country, ico, dic``.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from decimal import ROUND_HALF_UP, Decimal

from czech_accounting.vat import rules
from czech_accounting.vat.rules import VATRuleError

DAT = "http://www.stormware.cz/schema/version_2/data.xsd"
INV = "http://www.stormware.cz/schema/version_2/invoice.xsd"
TYP = "http://www.stormware.cz/schema/version_2/type.xsd"
for _prefix, _uri in (("dat", DAT), ("inv", INV), ("typ", TYP)):
    ET.register_namespace(_prefix, _uri)

HOME_CURRENCY = "CZK"
CENT = Decimal("0.01")
HALF = Decimal("0.5")
# With a discount on the grand total ERPNext lets the total differ from net + VAT by this much (taxes_and_totals.py).
TOTAL_TOLERANCE = Decimal("0.05")
NOT_IN_XML = re.compile("[^\\t\\n\\r\\x20-\\uD7FF\\uE000-\\uFFFD\\U00010000-\\U0010FFFF]")

# "Členění DPH" codes of the Czech Pohoda. Without one Pohoda books every invoice as a domestic supply.
# https://portal.pohoda.cz/dane-ucetnictvi-mzdy/dph/priznani-k-dph-v-programu-pohoda
VAT_CLASSIFICATION = {
    rules.DOMESTIC: "UD",
    rules.EU_SUPPLY: "UDdodEU",
    rules.EU_SERVICE: "USregEU",
    rules.EXPORT: "UVzboží",
    rules.EXEMPT_WITH_CREDIT: "UNost",
    rules.EXEMPT_WITHOUT_CREDIT: "UNosv",
    rules.OUT_OF_SCOPE: "UN",
}
RATE = {"standard": "high", "reduced": "low"}


def _decimal(value) -> Decimal:
    return Decimal(str(value or 0))


def _cents(value) -> Decimal:
    return _decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _add(parent, namespace: str, tag: str, text=None, **attributes):
    element = ET.SubElement(parent, f"{{{namespace}}}{tag}", attributes)
    if text is not None:
        # Control characters (a line break pasted from Word) are not allowed in XML in any form.
        element.text = NOT_IN_XML.sub(" ", str(text))
    return element


def _add_optional(parent, namespace: str, tag: str, text):
    if text:
        _add(parent, namespace, tag, text)


def _checked(label: str, value, limit: int) -> str:
    """Identifiers must fit the Pohoda field; a shortened number would be a different number."""
    value = str(value or "").strip()
    if len(value) > limit:
        raise VATRuleError("{0} '{1}' is longer than the {2} characters Pohoda allows.", label, value, limit)
    return value


def item_taxes(invoice: dict) -> list[Decimal]:
    """VAT of the invoice split into its items. The haléře left over from rounding go to the largest item, so the
    items always add up to the VAT posted in ERPNext."""
    amounts = [_cents(i["amount"]) for i in invoice["items"]]
    tax = _cents(invoice["tax"])
    if not rules.regime(rules.OUTPUT, invoice["supply_type"]).taxed:
        if tax:
            raise VATRuleError("Supply type '{0}' has no VAT, but the invoice does.", invoice["supply_type"])
        return [Decimal("0.00") for _ in amounts]
    taxes = [_cents(a * _decimal(invoice["rate"]) / 100) for a in amounts]
    difference = tax - sum(taxes)
    if abs(difference) > CENT * len(taxes):
        raise VATRuleError("VAT {0} does not match the rate {1} % of the items.", tax, invoice["rate"])
    largest = max(range(len(amounts)), key=lambda n: abs(amounts[n]))
    taxes[largest] += difference
    return taxes


def _check_totals(invoice: dict):
    """Items, VAT and the total must belong together; only the rounding may stand between them."""
    net, tax, grand_total, total = (_cents(invoice[k]) for k in ("net_total", "tax", "grand_total", "total"))
    if (sum(_cents(i["amount"]) for i in invoice["items"]) != net or abs(grand_total - net - tax) > TOTAL_TOLERANCE
            or abs(total - grand_total) > HALF):
        raise VATRuleError("Items, VAT and rounding do not add up to the invoice total {0}.", total)


def _rounding(invoice: dict) -> tuple[str, Decimal]:
    """The Pohoda rounding mode and the amount between items with VAT and the ERPNext total.

    The mode is ``none`` with a non-zero amount when no mode surely gives that total: a haléř without rounding to whole
    CZK, a foreign currency, or half a koruna of a credit note. ``_items`` then adds a line with the amount."""
    exact, total = _cents(invoice["net_total"]) + _cents(invoice["tax"]), _cents(invoice["total"])
    rounding = total - exact
    if rounding and invoice["currency"] == HOME_CURRENCY and total == total.to_integral_value():
        if abs(rounding) < HALF:
            return "math2one", rounding
        # ERPNext rounds exactly half a koruna down, Pohoda's mathematical rounding up.
        if exact > 0 and rounding == -HALF:
            return "down2one", rounding
    return "none", rounding


def _header(parent, invoice: dict):
    supply_type = invoice["supply_type"]
    if supply_type not in VAT_CLASSIFICATION:
        raise VATRuleError("Supply type '{0}' cannot be exported to Pohoda.", supply_type)
    header = _add(parent, INV, "invoiceHeader")
    is_return = invoice["is_return"]
    _add(header, INV, "invoiceType", "issuedCorrectiveTax" if is_return else "issuedInvoice")
    number = _checked("number", invoice["number"], 32)
    _add(_add(header, INV, "number"), TYP, "numberRequested", number, checkDuplicity="true")
    _add_optional(header, INV, "symVar", invoice["variable_symbol"])
    if is_return:
        _add_optional(header, INV, "symPar", invoice["original_variable_symbol"])
    _add(header, INV, "date", invoice["issue_date"])
    _add(header, INV, "dateTax", invoice["duzp"])
    _add(header, INV, "dateAccounting", invoice["issue_date"])
    if is_return:
        _add(header, INV, "dateKHDPH", invoice["duzp"])
    _add(header, INV, "dateDue", invoice["due_date"])
    if is_return:
        _add(header, INV, "dateApplicationVAT", invoice["vat_date"])
    _add(_add(header, INV, "classificationVAT"), TYP, "ids", VAT_CLASSIFICATION[supply_type])
    text = f"Faktura {number}"
    if is_return:
        text = f"Dobropis {number}"
        if invoice["original_number"]:
            text += f" k faktuře {invoice['original_number']}"
    _add(header, INV, "text", text)

    partner = invoice["partner"]
    address = _add(_add(header, INV, "partnerIdentity"), TYP, "address")
    for tag, limit in (("company", 255), ("city", 45), ("street", 64), ("zip", 15)):
        _add_optional(address, TYP, tag, (partner.get(tag) or "")[:limit])
    _add_optional(address, TYP, "ico", _checked("IČO", partner.get("ico"), 15))
    _add_optional(address, TYP, "dic", _checked("DIČ", partner.get("dic"), 18))
    if partner.get("country"):
        _add(_add(address, TYP, "country"), TYP, "ids", partner["country"])


def _unit_price(amount: Decimal, qty: Decimal) -> Decimal:
    price = (amount / qty).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP).normalize()
    return price if price.as_tuple().exponent < -2 else price.quantize(CENT)


def _items(parent, invoice: dict):
    taxed = rules.regime(rules.OUTPUT, invoice["supply_type"]).taxed
    rate = RATE[rules.rate_key(invoice["rate"])] if taxed else "none"
    currency_tag = "homeCurrency" if invoice["currency"] == HOME_CURRENCY else "foreignCurrency"
    detail = _add(parent, INV, "invoiceDetail")
    for item, tax in zip(invoice["items"], item_taxes(invoice)):
        qty, amount = _decimal(item["qty"]), _cents(item["amount"])
        if not qty:
            raise VATRuleError("Item '{0}' has zero quantity.", item["text"])
        element = _add(detail, INV, "invoiceItem")
        _add(element, INV, "text", item["text"][:90])
        _add(element, INV, "quantity", f"{qty.normalize():f}")
        _add_optional(element, INV, "unit", (item.get("unit") or "")[:10])
        _add(element, INV, "payVAT", "false")
        _add(element, INV, "rateVAT", rate)
        prices = _add(element, INV, currency_tag)
        _add(prices, TYP, "unitPrice", f"{_unit_price(amount, qty):f}")
        _add(prices, TYP, "price", amount)
        _add(prices, TYP, "priceVAT", tax)
    mode, rounding = _rounding(invoice)
    if rounding and mode == "none":
        element = _add(detail, INV, "invoiceItem")
        _add(element, INV, "text", "Zaokrouhlení")
        _add(element, INV, "quantity", 1)
        _add(element, INV, "payVAT", "false")
        _add(element, INV, "rateVAT", "none")
        prices = _add(element, INV, currency_tag)
        for tag, amount in (("unitPrice", rounding), ("price", rounding), ("priceVAT", _cents(0))):
            _add(prices, TYP, tag, amount)
        _add(_add(element, INV, "classificationVAT"), TYP, "ids", VAT_CLASSIFICATION[rules.OUT_OF_SCOPE])


def _summary(parent, invoice: dict):
    mode, rounding = _rounding(invoice)
    summary = _add(parent, INV, "invoiceSummary")
    # Always explicit: without these elements Pohoda applies the rounding set in its own global settings.
    _add(summary, INV, "roundingDocument", mode)
    _add(summary, INV, "roundingVAT", "none")
    if invoice["currency"] == HOME_CURRENCY:
        _add(_add(_add(summary, INV, "homeCurrency"), TYP, "round"), TYP, "priceRound",
             _cents(0) if mode == "none" else rounding)
        return
    foreign = _add(summary, INV, "foreignCurrency")
    _add(_add(foreign, TYP, "currency"), TYP, "ids", invoice["currency"])
    _add(foreign, TYP, "rate", f"{_decimal(invoice['conversion_rate']).normalize():f}")
    _add(foreign, TYP, "amount", 1)
    _add(foreign, TYP, "priceSum", _cents(invoice["total"]))


def data_pack_item(invoice: dict) -> ET.Element:
    """One invoice of the dataPack; ``VATRuleError`` says why it cannot be converted."""
    _check_totals(invoice)
    item = ET.Element(f"{{{DAT}}}dataPackItem", {"id": _checked("number", invoice["number"], 32), "version": "2.0"})
    element = _add(item, INV, "invoice", version="2.0")
    _header(element, invoice)
    _items(element, invoice)
    _summary(element, invoice)
    return item


def build(ico: str, items: list[ET.Element], note: str) -> bytes:
    """The dataPack with items from ``data_pack_item`` as Windows-1250 XML, the encoding Pohoda itself uses.

    ``dataPack/@id`` is the same for every export of a company and ``dataPackItem/@id`` is the invoice number: the
    pair is what Pohoda's "Kontrola duplicity dávek" compares with its import log.
    """
    if not items:
        raise VATRuleError("There is no issued invoice to export in this period.")
    root = ET.Element(f"{{{DAT}}}dataPack", {"version": "2.0", "id": f"czech_accounting-{ico}", "ico": ico,
                                             "application": "ERPNext czech_accounting", "note": note})
    root.extend(items)
    ET.indent(root)
    return ET.tostring(root, encoding="windows-1250", xml_declaration=True)
