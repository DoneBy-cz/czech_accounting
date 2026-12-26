"""QR Platba: Short Payment Descriptor (SPAYD 1.0) for Czech invoices.

Format by the Czech Banking Association, see https://qr-platba.cz/pro-vyvojare/specifikace-formatu/.
"""

import base64
import io
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MAX_AMOUNT = Decimal("9999999.99")
MAX_MESSAGE_LENGTH = 60
QR_CURRENCIES = ("CZK", "EUR")


def spayd(iban, amount, currency="CZK", variable_symbol=None, message=None, due_date=None, bic=None):
    """Return the SPAYD string; raise ValueError on input the format cannot carry."""
    iban = normalize_iban(iban)
    account = iban
    if bic:
        bic = re.sub(r"\s", "", bic).upper()
        if not re.fullmatch(r"[A-Z0-9]{8}([A-Z0-9]{3})?", bic):
            raise ValueError(f"Invalid BIC: {bic}")
        account = f"{iban}+{bic}"

    parts = ["SPD", "1.0", f"ACC:{account}", f"AM:{format_amount(amount)}"]

    currency = (currency or "").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError(f"Invalid currency code: {currency}")
    parts.append(f"CC:{currency}")

    if variable_symbol:
        variable_symbol = str(variable_symbol)
        if not re.fullmatch(r"\d{1,10}", variable_symbol):
            raise ValueError(f"Variable symbol must be 1 to 10 digits: {variable_symbol}")
        parts.append(f"X-VS:{variable_symbol}")

    if due_date:
        parts.append(f"DT:{format_date(due_date)}")

    if message:
        message = encode_value(strip_diacritics(message).strip()[:MAX_MESSAGE_LENGTH].strip())
        if message:
            parts.append(f"MSG:{message}")

    return "*".join(parts)


def normalize_iban(iban):
    """Uppercase IBAN without spaces, checked by the ISO 13616 mod-97 checksum."""
    iban = re.sub(r"\s", "", iban or "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        raise ValueError(f"Invalid IBAN: {iban}")
    digits = "".join(str(int(char, 36)) for char in iban[4:] + iban[:4])
    if int(digits) % 97 != 1:
        raise ValueError(f"Invalid IBAN checksum: {iban}")
    return iban


def format_amount(amount):
    try:
        value = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ValueError(f"Invalid amount: {amount}") from None
    if not Decimal("0") < value <= MAX_AMOUNT:
        raise ValueError(f"Amount must be above 0 and at most {MAX_AMOUNT}: {amount}")
    return f"{value:.2f}"


def format_date(value):
    """YYYYMMDD from a date/datetime or an ISO 'YYYY-MM-DD' string (Frappe stores dates as strings)."""
    if hasattr(value, "strftime"):
        return value.strftime("%Y%m%d")
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(value))
    if not match:
        raise ValueError(f"Invalid due date: {value}")
    return "".join(match.groups())


def strip_diacritics(text):
    # The spec allows UTF-8 via URL encoding, but recommends the QR alphanumeric set and not
    # every banking app decodes %XX in the message; plain ASCII reads the same everywhere.
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def encode_value(text):
    """URL-encode what a value must not carry raw: '*' (separator), '%' and non-printable chars."""
    return "".join(
        char if " " <= char <= "~" and char not in "*%" else "".join(f"%{byte:02X}" for byte in char.encode("utf-8"))
        for char in text
    )


def qr_svg_data_uri(text):
    """SVG QR code (error correction M as the spec asks for print) as a data URI."""
    import pyqrcode  # Frappe's own dependency (PyQRCode), so the app adds none.

    buffer = io.BytesIO()
    pyqrcode.create(text, error="M").svg(buffer, scale=1, background="#fff", xmldecl=False, omithw=True)
    return "data:image/svg+xml;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def invoice_qr(doc):
    """Jinja helper: QR Platba data URI for an unpaid Sales Invoice, or '' when none applies."""
    import frappe

    amount = invoice_amount_due(doc)
    if doc.is_return or amount <= 0 or doc.currency not in QR_CURRENCIES:
        return ""
    iban = company_iban(doc.company, doc.currency)
    if not iban:
        return ""
    try:
        text = spayd(iban, amount, doc.currency, doc.get("cz_variable_symbol"),
                     message=f"Faktura {doc.name}", due_date=doc.due_date)
    except ValueError:
        frappe.log_error(title="QR Platba", message=frappe.get_traceback())
        return ""
    return qr_svg_data_uri(text)


def invoice_amount_due(doc):
    """What is left to pay, in the invoice currency.

    ERPNext keeps outstanding_amount in the currency of the receivable account, and on a new foreign-currency
    draft it holds the company currency amount, so it is used only where both currencies are the same.
    """
    total = doc.rounded_total or doc.grand_total or 0
    if doc.is_return or doc.party_account_currency != doc.currency:
        return total
    if doc.docstatus == 0:
        return total - (doc.total_advance or 0)
    return doc.outstanding_amount or 0


def company_iban(company, currency):
    """IBAN of the company's bank account: same currency first, then the default one."""
    import frappe

    accounts = frappe.get_all(
        "Bank Account",
        filters={"company": company, "is_company_account": 1, "disabled": 0, "iban": ["is", "set"]},
        fields=["iban", "account"],
        order_by="is_default desc, creation asc",
    )
    for account in accounts:
        if account.account and frappe.get_cached_value("Account", account.account, "account_currency") == currency:
            return account.iban
    return accounts[0].iban if accounts else None
