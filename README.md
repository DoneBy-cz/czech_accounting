# czech_accounting

Czech statutory accounting for **ERPNext**: a Frappe app for any Czech company (s.r.o., a.s.,
OSVČ keeping double-entry books). It is an **extension, not a fork**: official `frappe` and
`erpnext` run unmodified and everything Czech lives in this app.

Maintained by [DoneBy](https://doneby.cz). It started as a copy of
[hlebtkachenko/czech_accounting](https://github.com/hlebtkachenko/czech_accounting) by Hleb
Tkachenko (MIT), with its full history, and continues here.

## What it does

| Area | Features |
|---|---|
| Chart of accounts | Statutory chart per Decree 500/2002 Coll., built on a new company in one call (`provision_czech_company`), foreign-currency receivable/payable accounts (`add_currency_accounts`) |
| Statements | Rozvaha, Výkaz zisku a ztráty (druhové členění), Účetní deník, Nezařazené účty, Nedokončená výroba |
| VAT (DPH) | Tax templates 21 % / 12 % and PDP; the invoice's VAT supply type fills and checks the tax rows; several rates and prices including VAT on one sales invoice ([how](docs/guides/several-vat-rates.md)); DUZP, date received and VAT period (§ 73(2)); report **Řádky přiznání DPH** (DPHDP3 lines); return (DPHDP3) and control statement (DPHKH1) XML for the tax portal (EPO), downloaded from that report (company header in the Company section *Czech tax filing*, reverse charge code on the invoice), tested against the official EPO XSDs |
| Pohoda | Issued invoices and credit notes of a VAT period as an import file for Stormware Pohoda, downloaded from **Řádky přiznání DPH** ([guide](docs/guides/pohoda-export.md)); valid against the official XSD, not yet tried in a real Pohoda |
| Quotations | Czech quotation print format (cenová nabídka): both parties with IČO and DIČ, validity, item code, VAT per rate, terms; same look as the invoice |
| Invoices | Czech tax invoice print format with the company's own look (*Company Logo* and *Print Accent Color* on the Company), VAT per rate; a credit note prints as *opravný daňový doklad* with the original number and the reason from *Remarks* (§ 45 of the VAT Act); account number, IBAN and variable symbol; footer from the Company's *Registration Details*, e-mail, phone and website; variable symbol, duplicate guard for received invoices (supplier + number, document and file fingerprint) that holds under concurrent imports |
| Czech texts | `translations/cs.csv` adds every text that Frappe and ERPNext 16 leave in English and corrects terms that confuse accountants (Submit = *Potvrdit*, Party = *Partner*, Fiscal Year = *Účetní rok*) |
| E-mails | One look for every e-mail ERPNext sends (`templates/emails`): white *Brand Logo* on the *Brand Color* of the default outgoing Email Account, logo inside the message; Czech texts missing in Frappe (password reset, invitations, sign-in codes) in `translations/cs.csv` |
| QR payment | QR Platba (SPAYD 1.0) on the Czech tax invoice for the outstanding amount in CZK or EUR: the company's bank account IBAN (same currency first, then the default one), variable symbol, due date |
| Exchange rates | Daily ČNB rates stored as Currency Exchange records (X → CZK, dated by publication) for enabled currencies after 14:45 on business days, so ERPNext uses the rate valid on the day (§ 4(5) VAT Act); backfill with `czech_accounting.integrations.cnb.import_rates` |
| Bank | Statement import from camt.053 (XML) and CSV on the Bank Account form; re-importing never duplicates; invoices suggested by variable symbol |
| Assets | Tax depreciation per § 31 / § 32 of the Income Tax Act next to accounting depreciation |
| ARES | "Load from ARES" on Customer and Supplier: name, IČO and DIČ by IČO from the public register, filling only empty fields; the registered address is shown, not created |
| API | `czech_accounting.api.import_received_invoice`, `import_bank_statement` and `lookup_ares` (read-only) for integrations and agents, under the caller's permissions |

The VAT XML still needs accountant sign-off before it is filed. Not yet: EC sales list (souhrnné hlášení),
ISDOC. See [docs/ROADMAP.md](docs/ROADMAP.md).

## Requirements

Frappe and ERPNext 16 on MariaDB (the database ERPNext supports natively). The app declares
`required_apps = ["erpnext"]`.

## Install

```bash
bench get-app https://github.com/DoneBy-cz/czech_accounting
bench --site <site> install-app czech_accounting
# on a new company without transactions:
bench --site <site> execute czech_accounting.setup.coa.provision_czech_company --kwargs '{"company": "<Company>"}'
```

`provision_czech_company` replaces the company's chart, so run it before the first document.

## Tests

```bash
bench --site <test-site> set-config allow_tests true
bench --site <test-site> run-tests --app czech_accounting
env/bin/python apps/czech_accounting/scripts/concurrency_check.py <test-site> 8   # concurrent imports, expects 1 invoice and 1 transaction
```

The tests create their own Czech company, so they run on a fresh site; CI runs them on every
pull request (ERPNext 16, MariaDB 11.8).

## Contributing

Issues and pull requests are welcome. Read [AGENTS.md](AGENTS.md) (rules for humans and
agents) and [.github/CONTRIBUTING.md](.github/CONTRIBUTING.md). Statutory outputs (chart, VAT,
statements) need a test with hand-written expected values.

## Safety

This repository is public and contains source only. Never commit credentials, `.env` files,
keys, backups, or any accounting or customer data.

## License

MIT. See [license.txt](license.txt).

96 texts in `translations/cs.csv` come from [kubeex/ERPNext_Czech](https://github.com/kubeex/ERPNext_Czech), MIT:

> MIT License
>
> Copyright (c) 2026 Kuban
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.
