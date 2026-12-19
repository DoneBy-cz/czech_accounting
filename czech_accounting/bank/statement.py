# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Bank statement parser (camt.053 XML or CSV) into transactions with a fingerprint. Pure, no Frappe.

The whole file is read and checked before anything is stored: one bad row rejects the whole
statement, so no half-imported statement exists that a second import would not complete.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from xml.etree import ElementTree as ET

from czech_accounting.vat.rules import variable_symbol


class StatementError(ValueError):
    """The statement cannot be read or has a bad row. ``template`` is an English, translatable
    message with ``{0}``-style placeholders."""

    def __init__(self, template: str, *args):
        super().__init__(template.format(*args))
        self.template, self.args_ = template, args


@dataclass(frozen=True)
class Transaction:
    date: date
    amount: Decimal  # positive = incoming, negative = outgoing
    currency: str
    variable_symbol: str
    counterparty_account: str
    counterparty_name: str
    message: str
    bank_reference: str
    fingerprint: str


def _date(text: str) -> date:
    text = (text or "").strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d. %m. %Y"):
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date()
        except ValueError:
            continue
    raise StatementError("Invalid date '{0}'.", text)


_SPACES = " \u00a0\u202f"  # space, no-break space and narrow no-break space: thousands groups in Czech exports


def _finite(value: Decimal, text: str) -> Decimal:
    if not value.is_finite() or value == 0:
        raise StatementError("Amount '{0}' must be a finite non-zero number.", text)
    return value


def _amount(text: str) -> Decimal:
    """CSV amount: finite, non-zero and unambiguous. Spaces only separate thousands in groups of
    three (1 234,50); the decimal separator is the last one; a single separator followed by exactly
    three digits (1,234) cannot be told from thousands and is rejected."""
    t = (text or "").strip().replace("−", "-")
    sign = ""
    if t[:1] in "+-":
        sign, t = t[0], t[1:]
    if re.search(f"[{_SPACES}]", t):
        if not re.fullmatch(f"[0-9]{{1,3}}(?:[{_SPACES}][0-9]{{3}})+(?:[.,][0-9]+)?", t):
            raise StatementError("Invalid amount '{0}' (thousands groups).", text)
        # Thousands groups already say the separator after them is decimal: 1 234,567 is unambiguous.
        return _finite(Decimal(sign + re.sub(f"[{_SPACES}]", "", t).replace(",", ".")), text)
    if not re.fullmatch(r"[0-9]+([.,][0-9]+)*", t):
        raise StatementError("Invalid amount '{0}'.", text)
    separators = re.findall(r"[.,]", t)
    if len(set(separators)) > 1:
        last = t[max(t.rfind("."), t.rfind(",")):][0]
        thousands = "." if last == "," else ","
        if t.count(last) != 1 or not re.fullmatch(r"[0-9]{1,3}(" + re.escape(thousands) + r"[0-9]{3})*" + re.escape(last) + "[0-9]+", t):
            raise StatementError("Amount '{0}' is ambiguous.", text)
        t = t.replace(thousands, "").replace(last, ".")
    elif separators:
        if len(separators) > 1 or len(t.rsplit(separators[0], 1)[1]) == 3:
            raise StatementError("Amount '{0}' is ambiguous (thousands or decimals).", text)
        t = t.replace(",", ".")
    return _finite(Decimal(sign + t), text)


def _xml_amount(text: str) -> Decimal:
    """A camt.053 amount is xs:decimal: a positive number with a dot and any number of decimals
    (826.450 is 826.45), nothing else."""
    t = (text or "").strip()
    if not re.fullmatch(r"\+?([0-9]+(\.[0-9]*)?|\.[0-9]+)", t):
        raise StatementError("camt.053 entry amount '{0}' must be a positive decimal with a dot; CdtDbtInd sets the direction.", text)
    return _finite(Decimal(t), text)


def _with_fingerprint(account: str, raw: list[dict]) -> list[Transaction]:
    """Add the fingerprint. Without a bank reference, identical rows of one file are numbered so two
    identical payments stay two."""
    keys = [(r["date"], r["amount"], r["currency"], r["variable_symbol"], r["counterparty_account"], r["message"]) for r in raw]
    seen: Counter = Counter()
    out = []
    for r, key in zip(raw, keys):
        if r["bank_reference"]:
            source = f"{account}|id|{r['bank_reference']}"
        else:
            order = seen[key]
            seen[key] += 1
            # The amount is written canonically so 100 and 100.00 from overlapping exports give the same fingerprint.
            source = "|".join([account, *(format(x.normalize(), "f") if isinstance(x, Decimal) else str(x) for x in key), str(order)])
        out.append(Transaction(fingerprint=hashlib.sha256(source.encode()).hexdigest(), **r))
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(node, *path):
    for name in path:
        node = next((c for c in node if _local(c.tag) == name), None)
        if node is None:
            return None
    return node


def _text(node, *path) -> str:
    n = _find(node, *path) if node is not None else None
    return (n.text or "").strip() if n is not None else ""


def _account_ids(stmt) -> set[str]:
    acct = _find(stmt, "Acct", "Id")
    if acct is None:
        return set()
    ids = [_text(acct, "IBAN"), _text(acct, "Othr", "Id")]
    return {re.sub(r"\s+", "", i).upper() for i in ids if i}


def _camt(content: bytes, account: str) -> list[Transaction]:
    if re.search(rb"<!(DOCTYPE|ENTITY)", content, re.I):
        raise StatementError("XML with a DOCTYPE declaration is not read.")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as e:
        raise StatementError("Invalid XML: {0}", e) from None
    raw = []
    for stmt in (e for e in root.iter() if _local(e.tag) == "Stmt"):
        if account not in _account_ids(stmt):
            raise StatementError("The statement belongs to another bank account than the one you import it to, or has no account number.")
        raw.extend(_camt_entries(stmt))
    if not raw:
        raise StatementError("The statement has no booked entry.")
    return _with_fingerprint(account, raw)


def _camt_entries(stmt) -> list[dict]:
    raw = []
    for entry in (e for e in stmt if _local(e.tag) == "Ntry"):
        status = _text(entry, "Sts") or _text(entry, "Sts", "Cd")
        if not status:
            raise StatementError("A statement entry has no status (Sts); it is unknown whether it is booked.")
        if status != "BOOK":
            continue
        direction = _text(entry, "CdtDbtInd")
        if direction not in ("CRDT", "DBIT"):
            raise StatementError("A statement entry has no valid credit/debit indicator (CdtDbtInd).")
        amt = _find(entry, "Amt")
        if amt is None or not (amt.text or "").strip():
            raise StatementError("A statement entry has no amount.")
        sign = -1 if direction == "DBIT" else 1
        amount = _xml_amount(amt.text) * sign
        details = next((e for e in entry.iter() if _local(e.tag) == "TxDtls"), None)
        structured = ""
        messages, counterparty, counterparty_account = [], "", ""
        if details is not None:
            for e in details.iter():
                tag = _local(e.tag)
                if tag == "Ref" and (e.text or "").strip() and structured == "":
                    structured = e.text.strip()
                if tag == "Ustrd" and (e.text or "").strip():
                    messages.append(e.text.strip())
            parties = _find(details, "RltdPties")
            if parties is not None:
                party = "Cdtr" if sign < 0 else "Dbtr"
                # .02 has the name directly in Cdtr/Nm, .08 in Cdtr/Pty/Nm.
                counterparty = _text(parties, party, "Nm") or _text(parties, party, "Pty", "Nm")
                counterparty_account = (_text(parties, party + "Acct", "Id", "IBAN")
                                        or _text(parties, party + "Acct", "Id", "Othr", "Id"))
        additional = _text(entry, "AddtlNtryInf")
        message = " ".join(messages) or additional
        symbol = variable_symbol(structured) if structured else ""
        if not symbol:
            m = re.search(r"\bVS[:\s]*([0-9]{1,10})\b", " ".join([*messages, additional]), re.I)
            symbol = variable_symbol(m.group(1)) if m else ""
        raw.append({
            "date": _date(_text(entry, "BookgDt", "Dt") or _text(entry, "BookgDt", "DtTm")
                          or _text(entry, "ValDt", "Dt") or _text(entry, "ValDt", "DtTm")),
            "amount": amount, "currency": amt.attrib.get("Ccy", ""), "variable_symbol": symbol,
            "counterparty_account": counterparty_account, "counterparty_name": counterparty, "message": message,
            "bank_reference": _text(entry, "AcctSvcrRef"),
        })
    return raw


# Column names in Czech bank CSV exports (and English ones).
_HEADERS = {
    "date": ("datum", "date", "datum zaúčtování", "datum zauctovani"),
    "amount": ("částka", "castka", "amount", "objem"),
    "currency": ("měna", "mena", "currency"),
    "variable_symbol": ("vs", "variabilní symbol", "variabilni symbol", "variable symbol"),
    "counterparty_account": ("protiúčet", "protiucet", "číslo protiúčtu", "counterparty account"),
    "counterparty_name": ("název protiúčtu", "protistrana", "counterparty", "nazev protiuctu"),
    "message": ("zpráva", "zprava", "message", "poznámka", "poznamka"),
    "bank_reference": ("id transakce", "id", "reference", "id pohybu"),
}


def _csv(content: bytes, account: str) -> list[Transaction]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1250")
    first = text.splitlines()[0] if text.strip() else ""
    delimiter = ";" if first.count(";") >= first.count(",") else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise StatementError("The CSV has no transaction.")
    header = [h.strip().lower() for h in rows[0]]
    column = {field: next((header.index(v) for v in names if v in header), None) for field, names in _HEADERS.items()}
    for required in ("date", "amount", "currency"):
        if column[required] is None:
            raise StatementError("The CSV has no column '{0}'.", _HEADERS[required][0])
    raw = []
    for number, r in enumerate(rows[1:], start=2):
        def cell(field):
            i = column[field]
            return r[i].strip() if i is not None and i < len(r) else ""
        try:
            raw.append({"date": _date(cell("date")), "amount": _amount(cell("amount")), "currency": cell("currency").upper(),
                        "variable_symbol": variable_symbol(cell("variable_symbol")),
                        "counterparty_account": cell("counterparty_account"), "counterparty_name": cell("counterparty_name"),
                        "message": cell("message"), "bank_reference": cell("bank_reference")})
        except StatementError as e:
            # Row messages carry at most one placeholder; shift it behind the row number.
            raise StatementError("Row {0}: " + e.template.replace("{0}", "{1}"), number, *e.args_) from None
    return _with_fingerprint(account, raw)


def parse(content: bytes, file_name: str, account: str) -> list[Transaction]:
    """``account`` is a stable bank account identifier (e.g. IBAN); it is part of the fingerprint."""
    if not account:
        raise StatementError("The bank account is required.")
    name = file_name.lower()
    start = content.lstrip()[:5]
    if name.endswith(".xml") or start.startswith(b"<?xml") or start.startswith(b"<Docu"):
        return _camt(content, account)
    if name.endswith(".csv"):
        return _csv(content, account)
    raise StatementError("Supported statements are camt.053 (XML) and CSV.")
