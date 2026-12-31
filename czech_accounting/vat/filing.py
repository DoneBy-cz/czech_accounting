# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""VAT return (DPHDP3) and control statement (DPHKH1) XML from ERPNext data, downloaded from the report
Řádky přiznání DPH and uploaded by the accountant to the tax portal (EPO).

The XML itself is built in ``czech_accounting.vat.epo``; this module reads the company and the invoices.
The invoices and the access checks are the ones of the report, so the XML matches what the report shows.
"""
from __future__ import annotations

import re

import frappe
from frappe import _
from frappe.utils import cint, today

from czech_accounting.czech_accounting.report.radky_priznani_dph import radky_priznani_dph as report
from czech_accounting.vat import epo, return_lines
from czech_accounting.vat.invoices import apply_rule
from czech_accounting.vat.rules import INPUT

FILING_ROLES = ("Accounts Manager", "Accounts User")
# The tax portal writes the state in Czech capitals (``stat`` in VetaP).
COUNTRY_NAMES = {"Czech Republic": "ČESKÁ REPUBLIKA", "Czechia": "ČESKÁ REPUBLIKA"}
PARTY = {"Sales Invoice": "customer", "Purchase Invoice": "supplier"}


def _address(company: str) -> dict:
    """The company's own address: the one marked as company address, then the primary one."""
    rows = frappe.get_all(
        "Address",
        filters=[["Dynamic Link", "link_doctype", "=", "Company"], ["Dynamic Link", "link_name", "=", company],
                 ["disabled", "=", 0]],
        fields=["address_line1", "city", "pincode", "country"],
        order_by="is_your_company_address desc, is_primary_address desc, creation asc",
        limit=1,
    )
    return rows[0] if rows else {}


def company_header(company: str) -> dict:
    """Header (VetaP) of the EPO filings from the Company and its address, in the shape the epo builders expect."""
    frappe.has_permission("Company", "read", company, throw=True)
    c = frappe.db.get_value("Company", company, ["company_name", "tax_id", "email", "phone_no", "cz_tax_office",
                                                  "cz_tax_office_branch", "cz_nace", "cz_vat_filer_email",
                                                  "cz_signatory_first_name", "cz_signatory_last_name",
                                                  "cz_signatory_position"], as_dict=True)
    missing = [label for label, value in ((_("Tax ID (DIČ)"), c.tax_id), (_("Číslo finančního úřadu"), c.cz_tax_office),
                                          (_("Signatory first name"), c.cz_signatory_first_name),
                                          (_("Signatory last name"), c.cz_signatory_last_name),
                                          (_("Signatory position"), c.cz_signatory_position)) if not (value or "").strip()]
    if missing:
        frappe.throw(_("Fill in on Company {0} (section Czech tax filing): {1}.").format(company, ", ".join(missing)),
                     title=_("VAT filing"))
    address = _address(company)
    street, house_number, orientation_number = epo.split_street(address.get("address_line1"))
    country = address.get("country") or ""
    return {
        "dic": c.tax_id, "typ_ds": "P", "name": c.company_name, "street": street, "house_number": house_number,
        "orientation_number": orientation_number, "city": address.get("city"), "pincode": address.get("pincode"),
        "country_name": COUNTRY_NAMES.get(country, country.upper()), "email": c.cz_vat_filer_email or c.email,
        "phone": c.phone_no, "tax_office": c.cz_tax_office, "tax_office_branch": c.cz_tax_office_branch, "nace": c.cz_nace,
        "signatory_first_name": c.cz_signatory_first_name, "signatory_last_name": c.cz_signatory_last_name,
        "signatory_position": c.cz_signatory_position,
    }


def _fields(doctype: str) -> list[str]:
    fields = [PARTY[doctype], "base_grand_total", "cz_duzp", "posting_date", "cz_reverse_charge_code", "is_return",
              "return_against"]
    if doctype == "Purchase Invoice":
        fields.append("bill_no")
    if frappe.get_meta(doctype).has_field("tax_id"):
        fields.append("tax_id")
    return fields


def control_statement_documents(company: str, period: str) -> list[dict]:
    """Submitted invoices of a period in the shape ``epo.classify_control_statement`` expects."""
    out = []
    for direction, tax_table, rows in report.invoices(company, period, fields={d: _fields(d) for d in PARTY}):
        doctype = "Purchase Invoice" if direction == INPUT else "Sales Invoice"
        party_doctype = PARTY[doctype].title()
        for d in rows:
            party_tax_id = frappe.db.get_value(party_doctype, d[PARTY[doctype]], "tax_id") or d.get("tax_id")
            gross = d.base_grand_total
            document = {"gross": gross, "number": (d.get("bill_no") or "").strip() or d.name,
                        "duzp": d.cz_duzp or d.posting_date, "party_tax_id": party_tax_id,
                        "reverse_charge_code": d.cz_reverse_charge_code, "is_return": bool(cint(d.is_return))}
            if document["is_return"] and d.return_against:
                # A corrective document goes to the section of the original document (GFŘ guidance to DPHKH1).
                document["limit_gross"] = frappe.db.get_value(doctype, d.return_against, "base_grand_total")
            out.extend({**line, **document} for line in report.document_lines(direction, d, tax_table))
    return out


def _file_name(form: str, header: dict, period: str) -> str:
    return f"{form}_{re.sub(r'[^0-9A-Za-z]', '', header['dic']).upper()}_{period}.xml"


def send_xml(filename: str, content: bytes):
    frappe.response.filename = filename
    frappe.response.filecontent = content
    frappe.response.content_type = "application/xml"
    frappe.response.type = "download"


def vat_return_xml(company: str, period: str, form: str = "B") -> tuple[str, bytes]:
    vat_return = return_lines.build(report.documents(company, period))
    header = company_header(company)
    return _file_name("DPHDP3", header, period), apply_rule(epo.build_dphdp3, header, period, vat_return, today(), form)


def control_statement_xml(company: str, period: str, form: str = "B") -> tuple[str, bytes]:
    sections = apply_rule(epo.classify_control_statement, control_statement_documents(company, period))
    header = company_header(company)
    return _file_name("DPHKH1", header, period), apply_rule(epo.build_dphkh1, header, period, sections, today(), form)


@frappe.whitelist()
def download_vat_return(company: str, period: str, form: str = "B"):
    """DPHDP3 XML of a monthly VAT period as a file download."""
    frappe.only_for(FILING_ROLES)
    send_xml(*vat_return_xml(company, period, form))


@frappe.whitelist()
def download_control_statement(company: str, period: str, form: str = "B"):
    """DPHKH1 XML of a monthly VAT period as a file download."""
    frappe.only_for(FILING_ROLES)
    send_xml(*control_statement_xml(company, period, form))
