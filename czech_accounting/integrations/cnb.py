# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Daily ČNB (Czech National Bank) exchange rates stored as ERPNext Currency Exchange records.

§ 4(5) of the VAT Act: a foreign-currency amount is converted at the rate published by ČNB valid
on the date of the taxable supply; for a day without publication the last published rate applies.
ERPNext's ``get_exchange_rate`` takes the latest Currency Exchange record dated on or before the
transaction date before it asks any online provider, so a record per publication day (dated with
the publication date from the file) covers weekends and holidays without touching core.

ČNB publishes the rates on business days after 14:30 Prague time. Asking for a day without
publication (or for a future day) returns the last published file, with its own date in the
first line.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

try:
    from frappe import whitelist
except ImportError:  # the pure unit tests run without frappe
    def whitelist():
        return lambda fn: fn

DAILY_URL = ("https://www.cnb.cz/cs/financni-trhy/devizovy-trh/kurzy-devizoveho-trhu/"
             "kurzy-devizoveho-trhu/denni_kurz.txt")
BASE_CURRENCY = "CZK"
TIMEOUT_SECONDS = 10
MAX_IMPORT_DAYS = 400
HEADER = "země|měna|množství|kód|kurz"


class CNBRateError(ValueError):
    """The ČNB rates cannot be fetched or read. ``template`` is an English, translatable message
    with ``{0}``-style placeholders; callers translate it with ``_(template).format(*args)``."""

    def __init__(self, template: str, *args):
        super().__init__(template.format(*args))
        self.template, self.args_ = template, args


def parse_daily_rates(text: str) -> tuple[date, dict[str, Decimal]]:
    """Publication date and CZK per ONE unit of each currency from the ČNB daily file.

    Line 1 is ``18.12.2026 #243``, line 2 the header, then ``EMU|euro|1|EUR|24,500`` rows; the
    rate is for ``množství`` units (e.g. 100 JPY), so it is divided by the amount.
    """
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if len(lines) < 3:
        raise CNBRateError("The ČNB rate file is empty or incomplete.")
    match = re.fullmatch(r"(\d{2}\.\d{2}\.\d{4}) #\d+", lines[0])
    if not match:
        raise CNBRateError("The ČNB rate file has an unexpected first line: {0}", lines[0])
    try:
        published = datetime.strptime(match.group(1), "%d.%m.%Y").date()
    except ValueError:
        raise CNBRateError("The ČNB rate file has an invalid date: {0}", match.group(1)) from None
    if lines[1] != HEADER:
        raise CNBRateError("The ČNB rate file has an unexpected header: {0}", lines[1])
    rates = {}
    for line in lines[2:]:
        parts = line.split("|")
        if len(parts) != 5:
            raise CNBRateError("The ČNB rate file has an invalid row: {0}", line)
        code = parts[3].strip().upper()
        try:
            amount = Decimal(parts[2].strip())
            rate = Decimal(parts[4].strip().replace(",", "."))
        except InvalidOperation:
            raise CNBRateError("The ČNB rate file has an invalid row: {0}", line) from None
        if not re.fullmatch(r"[A-Z]{3}", code) or amount <= 0 or rate <= 0:
            raise CNBRateError("The ČNB rate file has an invalid row: {0}", line)
        rates[code] = rate / amount
    return published, rates


def fetch_daily_rates(day: date | None = None) -> tuple[date, dict[str, Decimal]]:
    """Download and parse the ČNB file valid on ``day`` (default: today)."""
    import requests

    day = day or date.today()
    try:
        response = requests.get(DAILY_URL, params={"date": day.strftime("%d.%m.%Y")}, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
    except requests.RequestException as e:
        raise CNBRateError("ČNB exchange rates for {0} could not be downloaded: {1}", day.isoformat(), str(e)) from None
    response.encoding = "utf-8"
    return parse_daily_rates(response.text)


def business_days(from_date: date, to_date: date) -> list[date]:
    """Monday to Friday between the dates, inclusive. Public holidays stay in: ČNB answers them
    with the last published file, which is then stored only once."""
    days, day = [], from_date
    while day <= to_date:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def _throw(error: CNBRateError):
    import frappe
    from frappe import _

    frappe.throw(_(error.template).format(*error.args_), title=_("ČNB exchange rates"))


def store_rates(day: date | None = None, currencies: list[str] | None = None) -> dict:
    """Fetch the ČNB rates valid on ``day`` and upsert one Currency Exchange record (X → CZK, for
    buying and selling) per currency, dated with the publication date from the file.

    Currencies: the ones passed, otherwise every enabled Currency except CZK. An identical record
    is left alone; a record with a different rate is updated. Returns a summary.
    """
    import frappe
    from frappe.utils import flt

    try:
        published, rates = fetch_daily_rates(day)
    except CNBRateError as e:
        _throw(e)
    if currencies is None:
        currencies = frappe.get_all("Currency", filters={"enabled": 1}, pluck="name")
    summary = {"date": published.isoformat(), "created": [], "updated": [], "unchanged": [], "missing": []}
    for currency in sorted({c.upper() for c in currencies} - {BASE_CURRENCY}):
        if currency not in rates:
            summary["missing"].append(currency)
            continue
        rate = float(rates[currency])
        name = frappe.db.get_value("Currency Exchange", {"from_currency": currency, "to_currency": BASE_CURRENCY,
                                                         "date": published, "for_buying": 1, "for_selling": 1})
        if not name:
            frappe.get_doc({"doctype": "Currency Exchange", "from_currency": currency, "to_currency": BASE_CURRENCY,
                            "date": published, "exchange_rate": rate, "for_buying": 1, "for_selling": 1}).insert()
            summary["created"].append(currency)
            continue
        record = frappe.get_doc("Currency Exchange", name)
        if flt(record.exchange_rate, 9) == flt(rate, 9):
            summary["unchanged"].append(currency)
            continue
        record.exchange_rate = rate
        record.save()
        summary["updated"].append(currency)
    return summary


def store_today():
    """Scheduler entry point: store the latest published rates. Idempotent, so it serves both
    the run after the 14:30 publication and the daily safety run (at midnight it fills in the
    previous business day if the afternoon run failed)."""
    import frappe
    from frappe.utils import getdate

    summary = store_rates(getdate())
    frappe.logger("czech_accounting").info({"cnb_rates": summary})
    return summary


def import_range(from_date: date, to_date: date, currencies: list[str] | None = None) -> list[dict]:
    summaries, seen = [], set()
    for day in business_days(from_date, to_date):
        summary = store_rates(day, currencies)
        if summary["date"] not in seen:
            seen.add(summary["date"])
            summaries.append(summary)
    return summaries


@whitelist()
def import_rates(from_date, to_date=None, currencies=None):
    """Backfill ČNB rates for each business day in the range (at most ``MAX_IMPORT_DAYS``).

    Ranges over a month run as a background job; shorter ones return the summaries at once.
    """
    import frappe
    from frappe import _
    from frappe.utils import getdate

    frappe.only_for("Accounts Manager")
    from_date, to_date = getdate(from_date), getdate(to_date) if to_date else getdate()
    if from_date > to_date:
        frappe.throw(_("The start date {0} is after the end date {1}.").format(from_date, to_date))
    if (to_date - from_date).days + 1 > MAX_IMPORT_DAYS:
        frappe.throw(_("Import at most {0} days of ČNB rates at once.").format(MAX_IMPORT_DAYS))
    if isinstance(currencies, str):
        currencies = [c.strip() for c in currencies.split(",") if c.strip()]
    if (to_date - from_date).days > 31:
        frappe.enqueue("czech_accounting.integrations.cnb.import_range", queue="long", timeout=3600,
                       from_date=from_date, to_date=to_date, currencies=currencies)
        return {"queued": True, "from_date": from_date.isoformat(), "to_date": to_date.isoformat()}
    return import_range(from_date, to_date, currencies)
