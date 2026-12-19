# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""ARES (the Czech register of economic subjects): look up a company by IČO.

Pure module, no Frappe: the whitelisted read-only suggestion for Desk is
``czech_accounting.api.lookup_ares``. Nothing here writes to the database.
"""
from __future__ import annotations

import requests

ARES_URL = "https://ares.gov.cz/ekonomicke-subjekty-v-be/rest/ekonomicke-subjekty/{0}"
TIMEOUT_SECONDS = 10
ICO_WEIGHTS = (8, 7, 6, 5, 4, 3, 2)


class AresError(ValueError):
    """The lookup failed. ``template`` is an English, translatable message with ``{0}``-style
    placeholders; callers translate it with ``_(template).format(*args)``."""

    def __init__(self, template: str, *args):
        super().__init__(template.format(*args))
        self.template, self.args_ = template, args


def valid_ico(ico: str) -> bool:
    """True for an 8-digit IČO with a valid mod-11 check digit."""
    if not isinstance(ico, str) or len(ico) != 8 or not ico.isascii() or not ico.isdigit():
        return False
    total = sum(int(digit) * weight for digit, weight in zip(ico, ICO_WEIGHTS))
    return (11 - total % 11) % 10 == int(ico[7])


def parse_subject(data: dict) -> dict:
    """Map an ARES ``ekonomicke-subjekty/{ico}`` response to the party fields we suggest."""
    seat = data.get("sidlo") or {}
    house_number = seat.get("cisloDomovni")
    number = str(house_number) if house_number else ""
    if seat.get("typCisloDomovni") == 2 and number:
        number = "č.ev. " + number  # evidence number (recreational buildings), not a descriptive one
    if seat.get("cisloOrientacni"):
        orientation = f"{seat['cisloOrientacni']}{seat.get('cisloOrientacniPismeno', '')}"
        number = f"{number}/{orientation}" if number else orientation
    # Without a street, the Czech postal convention puts the part of the municipality before the number.
    place = seat.get("nazevUlice") or seat.get("nazevCastiObce") or ""
    pincode = seat.get("psc")
    return {
        "ico": data.get("ico") or "",
        "name": data.get("obchodniJmeno") or "",
        "tax_id": data.get("dic") or "",
        "address_line1": " ".join(part for part in (place, number) if part),
        "city": seat.get("nazevObce") or "",
        "pincode": str(pincode).replace(" ", "").zfill(5) if pincode else "",
        "country": "Czech Republic",
        "text_address": seat.get("textovaAdresa") or "",
    }


def fetch_subject(ico: str) -> dict:
    """Fetch and parse one subject from ARES; raise ``AresError`` for a bad IČO, unknown subject or failure."""
    ico = (ico or "").replace(" ", "")
    if not valid_ico(ico):
        raise AresError("{0} is not a valid IČO.", ico)
    try:
        response = requests.get(ARES_URL.format(ico), timeout=TIMEOUT_SECONDS, headers={"Accept": "application/json"})
    except requests.RequestException as e:
        raise AresError("ARES is not reachable: {0}", e) from e
    if response.status_code == 404:
        raise AresError("ARES has no subject with IČO {0}.", ico)
    if response.status_code != 200:
        raise AresError("ARES returned HTTP {0}.", response.status_code)
    try:
        data = response.json()
    except ValueError as e:
        raise AresError("ARES returned an unreadable response.") from e
    return parse_subject(data)

