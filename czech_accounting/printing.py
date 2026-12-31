"""Jinja helpers for the Czech print formats (templates/print/czech_document.html)."""

import base64
import json
import mimetypes
import re
from pathlib import Path

from czech_accounting.qr_payment import company_iban, normalize_iban
from czech_accounting.vat.rules import OUT_OF_SCOPE

FONTS = Path(__file__).parent / "fonts"  # Montserrat, subset to the Latin script (licence in fonts/OFL.txt)


def print_font_css():
    """@font-face rules with the font inside, so a PDF does not depend on built assets or a reachable site."""
    return "\n".join(
        f"@font-face {{ font-family: 'CZ Montserrat'; font-weight: {weight}; "
        f"src: url({data_uri((FONTS / f'montserrat-{weight}.woff2').read_bytes(), 'font/woff2')}) format('woff2'); }}"
        for weight in (400, 500, 600, 700)
    )


def company_logo(company):
    """Company Logo as a data URI, for the same reason; '' when the company has none or its file is gone.

    The file is read without the user's permissions, so only an image that is public or attached to this company is used.
    """
    import frappe

    url = frappe.get_cached_value("Company", company, "company_logo")
    mime = mimetypes.guess_type(url or "")[0] or ""
    if not mime.startswith("image/"):
        return ""
    for file in frappe.get_all("File", {"file_url": url}, ["name", "is_private", "attached_to_doctype", "attached_to_name"]):
        if not file.is_private or (file.attached_to_doctype, file.attached_to_name) == ("Company", company):
            try:
                return data_uri(frappe.get_doc("File", file.name).get_content(encodings=[]), mime)
            except OSError:
                return ""
    return ""


def print_accent_color(value):
    """The value goes into CSS, so nothing but a hex colour passes; black otherwise."""
    return value if re.fullmatch(r"#[0-9a-fA-F]{3,8}", value or "") else "#1d1d1b"


def data_uri(content, mime):
    return f"data:{mime};base64,{base64.b64encode(content).decode('ascii')}"


def invoice_bank_details(doc):
    """Account number and IBAN the invoice is payable to (the same account as in the QR code), or None."""
    if doc.is_return:
        return None
    try:
        iban = normalize_iban(company_iban(doc.company, doc.currency))
    except ValueError:
        return None
    return {"account": czech_account_number(iban), "iban": " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))}


def czech_account_number(iban):
    """'19-2000145399/0800' from a Czech IBAN (bank 4, prefix 6, number 10 digits), '' for other countries."""
    if not iban.startswith("CZ"):
        return ""
    bank, prefix, number = iban[4:8], iban[8:14].lstrip("0"), iban[14:].lstrip("0")
    return f"{prefix}-{number}/{bank}" if prefix else f"{number}/{bank}"


def item_vat_rate(item, tax):
    """The item's own rate for the tax row (item tax template), otherwise the rate of the row, as '21 %' or '12,5 %';
    '–' for an item the tax does not apply to."""
    rate = json.loads(item.item_tax_rate or "{}").get(tax.account_head, tax.rate)
    return "–" if rate == "N/A" else rate_text(rate)


def rate_text(rate):
    return f"{float(rate):g}\xa0%".replace(".", ",")


def vat_breakdown(doc):
    """Base and VAT per rate in company currency (§ 29 (1) j-l of the VAT Act), unless all items have the rate of the tax row."""
    base, vat, taxed = {}, {}, set()
    for row in doc.item_wise_tax_details:
        if row.rate:
            base[row.rate] = base.get(row.rate, 0) + row.taxable_amount
            vat[row.rate] = vat.get(row.rate, 0) + row.amount
            taxed.add(row.item_row)
    lines = [{"label": rate_text(rate), "base": base[rate], "vat": vat[rate]} for rate in sorted(base, reverse=True)]
    untaxed = [item.base_net_amount for item in doc.items if item.name not in taxed]
    if lines and untaxed:
        lines.append({"label": "Nepodléhá DPH", "base": sum(untaxed), "vat": None})
    return [] if len(lines) == 1 and set(base) <= {tax.rate for tax in doc.taxes} else lines


def total_rounding(doc):
    """What rounding adds to the printed base and VAT to make the total: the Rounding Adjustment and, for prices including VAT, the
    haléř ERPNext adds to Grand Total and posts to the round-off account. ERPNext does so up to 5 units of the last decimal place
    (adjust_grand_total_for_inclusive_tax); a bigger difference is not rounding, so it is left out and the total visibly does not add up."""
    places = doc.precision("grand_total")
    haler = round(doc.grand_total - doc.net_total - sum(tax.tax_amount_after_discount_amount for tax in doc.taxes), places)
    if abs(haler) > 5 / 10**places:
        haler = 0
    return round(haler + (doc.rounding_adjustment if doc.rounded_total else 0), places)


def is_tax_document(doc):
    """False for an invoice whose items are all outside VAT (sale of vouchers); it has no base, VAT or date of taxable supply."""
    return doc.get("cz_vat_supply_type") != OUT_OF_SCOPE and any(
        "N/A" not in json.loads(item.item_tax_rate or "{}").values() for item in doc.items)


def correction_reason(doc):
    """Remarks of a credit note (§ 45 (1) g of the VAT Act), '' for a text ERPNext puts into empty Remarks by itself."""
    import frappe
    from frappe import _

    remarks = (doc.remarks or "").strip()
    for lang in {"en", "cs", frappe.local.lang}:
        order = re.escape(_("Against Customer Order {0}", lang).format(doc.po_no))
        dated = re.escape(_("dated {0}", lang)).replace(r"\{0\}", r"[\d\W]+")
        if remarks in ("No Remarks", _("No Remarks", lang)) or doc.po_no and re.fullmatch(f"{order}( {dated})?", remarks):
            return ""
    return remarks
