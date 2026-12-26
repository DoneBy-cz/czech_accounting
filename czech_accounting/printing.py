"""Jinja helpers for the Czech print formats (templates/print/czech_document.html)."""

import base64
import json
import mimetypes
from pathlib import Path

from czech_accounting.qr_payment import company_iban, normalize_iban

FONTS = Path(__file__).parent / "fonts"  # Montserrat, subset to the Latin script (licence in fonts/OFL.txt)


def print_font_css():
    """@font-face rules with the font inside, so a PDF does not depend on built assets or a reachable site."""
    return "\n".join(
        f"@font-face {{ font-family: 'CZ Montserrat'; font-weight: {weight}; "
        f"src: url({data_uri((FONTS / f'montserrat-{weight}.woff2').read_bytes(), 'font/woff2')}) format('woff2'); }}"
        for weight in (400, 500, 600, 700)
    )


def company_logo(company):
    """Company Logo as a data URI, for the same reason; '' when the company has none or its file is gone."""
    import frappe

    url = frappe.get_cached_value("Company", company, "company_logo")
    name = url and frappe.db.get_value("File", {"file_url": url})
    if not name:
        return ""
    try:
        content = frappe.get_doc("File", name).get_content(encodings=[])
    except OSError:
        return ""
    return data_uri(content, mimetypes.guess_type(url)[0] or "image/png")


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
    """The item's own rate for the tax row (item tax template), otherwise the rate of the row, as '21' or '12,5'."""
    own = json.loads(item.item_tax_rate or "{}")
    return f"{float(own.get(tax.account_head, tax.rate)):g}".replace(".", ",")
