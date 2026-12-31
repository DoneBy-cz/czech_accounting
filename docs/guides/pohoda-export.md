# Issued invoices to Pohoda

For companies that issue invoices in ERPNext while their accountant still keeps the books in Stormware Pohoda.
The file has the submitted sales invoices and credit notes of one monthly VAT period.

**Status: the import has not been tried in a real Pohoda.** The file is valid against the official XSD and its
totals equal ERPNext. An accountant must import [pohoda-export-sample.xml](pohoda-export-sample.xml) (invented data)
into a test accounting unit before the first real use, see [Trying the import](#trying-the-import).

## Use

1. In ERPNext fill in the *IČO* on the Company and on Czech customers.
2. Open the report **Řádky přiznání DPH**, choose the company and the VAT period and click **Download issued invoices
   for Pohoda**. It needs the role Accounts User or Accounts Manager and read access to all invoices of the period.
3. In Pohoda back up the accounting unit and import the file: *Soubor / Datová komunikace / XML import/export*. In the
   wizard **turn on "Kontrola duplicity dávek"**.
4. Read the import log: every invoice is either created or refused with a reason.
5. Post the invoices (předkontace); the file has none, so Pohoda uses the default of the user's settings.

Before the first import, open the list *Členění DPH* in Pohoda and tick **Nabízet** for the codes below that you use.
According to [other exporters](https://faktio.app/help/article/podklady-pro-ucetni) Pohoda otherwise silently uses the
domestic code `UD`.

| VAT supply type | Členění DPH | Line of the return |
|---|---|---|
| Domestic | `UD` | 1, 2 |
| EU supply | `UDdodEU` | 20 |
| EU service (§ 9/1) | `USregEU` | 21 |
| Export (third country) | `UVzboží` | 22 |
| Exempt with credit (§ 63) | `UNost` | 26 |
| Exempt without credit (§ 51) | `UNosv` | 50 |
| Out of scope | `UN` | none |

Sources: [Pohoda portal](https://portal.pohoda.cz/dane-ucetnictvi-mzdy/dph/priznani-k-dph-v-programu-pohoda); `UNost`
and `UNosv` from Faktio (link above). The accountant should confirm the codes.

## Repeated import

Importing the same or an overlapping file again must not create a second invoice. The file uses both official checks:

- `numberRequested checkDuplicity="true"`: Pohoda refuses an invoice whose number already exists (`type.xsd`).
- A stable `dataPack/@id` per company and `dataPackItem/@id` equal to the invoice number: with
  ["Kontrola duplicity dávek"](https://www.stormware.cz/prirucka-pohoda-online/datova_komunikace/xml_import-export)
  turned on Pohoda skips what its import log already has.

`extId` is only a reference, Pohoda does not check it for duplicates. The import
[only creates invoices](https://api.stormware.cz/pohoda/xml-import-podporovana-data/faktury/faktury): one cancelled or
amended in ERPNext after the import must be corrected in Pohoda by hand.

## What is in the file

- Amounts are net per item after all discounts. The VAT of the items adds up to the VAT posted in ERPNext; haléře left
  over from rounding go to the largest item.
- A credit note is `issuedCorrectiveTax` with negative quantities. It refers to the original invoice by its variable
  symbol in *Párový symbol* and by its number in the text. `correctiveDocument` is not used: according to the XSD Pohoda
  then copies the original and ignores the items in the file, so a partial credit note would be wrong.
- Rounding to whole CZK is explicit, otherwise Pohoda applies the user's own settings.
- An invoice in a foreign currency has the amounts in that currency and the ERPNext rate. Pohoda computes CZK itself, so
  CZK amounts may differ from ERPNext by haléře.

The export stops with a message naming the invoice, and no file is created, when an invoice cannot be converted:
domestic reverse charge (needs the code of the supply per item), items with different VAT rates, a debit note, rounding
in a foreign currency, a rate other than 21 % and 12 %, totals that do not add up, or an invoice without a VAT period.

## Trying the import

[POHODA Start](https://www.stormware.cz/pohoda/start/) is free with a limited number of records. Create a test accounting
unit with the IČO of the file (`12345678` in the sample; Pohoda refuses a file of another company) and import the sample.
Check:

1. All four documents are created, the credit note as *Opravný daňový doklad*.
2. Totals: 1 615.00 CZK, 33.73 CZK, -121.00 CZK, 1 000.00 EUR.
3. The second import of the same file creates nothing.
4. The EU supply is on line 20 of the VAT return.

The official schemas are not in this repository: Stormware publishes them for download, but we found no licence that
allows redistribution. The test `test_matches_official_schema` downloads them from
`https://www.stormware.cz/schema/version_2/data.xsd` and is skipped when they cannot be reached.

## Existing solutions (checked December 2026)

| Solution | Licence, last activity | Why not used |
|---|---|---|
| ERPNext / Frappe apps | none found on GitHub | |
| [InvoiceGenerator](https://github.com/by-cx/InvoiceGenerator) (Python) | BSD, 2026-08 | no credit notes, currencies or rounding; reduced rate 15 %; an unknown rate is only a warning |
| [Salamek/pohoda](https://github.com/Salamek/pohoda) (Python) | LGPL-3, 2024-03 | licence; pins `lxml` 4.9, Frappe has 6 |
| [riesenia/pohoda](https://github.com/riesenia/pohoda), [PHP-Pohoda-Connector](https://github.com/VitexSoftware/PHP-Pohoda-Connector) | MIT, 2026 | PHP |
| [dg/pohoda-mcp](https://github.com/dg/pohoda-mcp) | MIT, 2026-12 | PHP; source of the finding that Czech Pohoda refuses `issuedCreditNotice` |
| [barani_pohoda_export](https://github.com/barani-design/barani_pohoda_export) (Odoo 16) | LGPL-3, 2026-06 | licence, tied to Odoo |
| [Fakturoid](https://www.fakturoid.cz/podpora/ucetni-program/import-pohoda) | service | the model: XML without předkontace, posted after the import |
| ISDOC import in Pohoda | format | only for received invoices: Pohoda checks that the buyer is the accounting unit |

Hence a small generator without a new dependency, written from the
[official schemas](https://www.stormware.cz/pohoda/xml/seznamschemat/).

## Next steps (not built)

- **Received invoices:** the same file with `receivedInvoice`, the supplier's number and the input VAT codes;
  self-assessed VAT needs an internal document in Pohoda. Medium: about the size of this export again.
- **Sending through [mServer](https://www.stormware.cz/pohoda/xml/mserver/):** a scheduled job posting the same XML and
  storing the response per invoice. Larger: credentials, a network path to the accountant's Pohoda, error handling. Only
  after the manual import has proved itself.
