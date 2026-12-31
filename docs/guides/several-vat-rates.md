# Several VAT rates on one sales invoice

A sales invoice or credit note with the VAT supply type **Domestic** may mix items at 21 %, at 12 % and items not subject
to VAT, with prices excluding or including VAT and with discounts on a row or on the total.

## Setup (standard ERPNext, no extra fields)

One **Item Tax Template** per rate, always with the output VAT account `343.200`:

| Item | Item Tax Template |
|---|---|
| 21 % or 12 % | Tax Rate 21 or 12 |
| Not subject to VAT, e.g. the transfer of a multi-purpose voucher (§ 15b of the VAT Act) | **Not Applicable** ticked |

Set the template on the Item, or on the invoice row. For prices including VAT, tick *Is this Tax included in Basic Rate?*
on the tax row of the invoice (or of its Sales Taxes and Charges Template).

**VAT Rate** (`cz_vat_rate`) on the invoice is the rate of the invoice's tax row, so of the items **without** a template.
It is not "the rate of the document": the return reads the rate of each item.

## What the return and the control statement take

- Base and tax per rate come from ERPNext's own *Item Wise Tax Detail*, in company currency and after discounts, so the
  tax matches account `343.200`. An invoice without Item Tax Templates is reported exactly as before.
- Items marked Not Applicable are in no line of the return or control statement.
- One document is one row of the control statement, with the base and tax of each rate. The 10 000 CZK limit (A.4 / A.5)
  compares the total of the whole document. The Financial Administration says so for exempt supplies on the same document
  ([questions and answers, part III](https://financnisprava.gov.cz/cs/dane/dane/dan-z-pridane-hodnoty/kontrolni-hlaseni-dph/caste-dotazy-a-odpovedi));
  for items not subject to VAT it is our reading and **needs accountant sign-off**.

## What is refused

- **0 % on a taxed invoice.** There is no such Czech rate, and zero does not say whether the supply is exempt (and on which
  line of the return) or not subject to VAT. Use Not Applicable, or a separate invoice with the matching supply type.
- A rate other than 21 or 12 (valid since 2024-01-01), or another tax account in the template.
- Item rates on other supply types. **Out of scope** accepts only templates without a rate.
- **Received invoices** are unchanged: one rate per document, prices without VAT.
