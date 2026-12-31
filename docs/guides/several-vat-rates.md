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
- If those details are missing for a taxed item, or do not add up to the VAT of the invoice, the report and both XML files stop
  with the invoice number instead of leaving the difference out.
- In a foreign currency the base of one rate may differ from the income account by 0.01 to 0.02 CZK: ERPNext rounds the detail and the
  ledger separately. The VAT matches the ledger exactly.
- Items marked Not Applicable are in no line of the return or control statement.
- One document is one row of the control statement, with the base and tax of each rate. The 10 000 CZK limit (A.4 / A.5)
  compares the total of the whole document. The Financial Administration says so for exempt supplies on the same document
  ([questions and answers, part III](https://financnisprava.gov.cz/cs/dane/dane/dan-z-pridane-hodnoty/kontrolni-hlaseni-dph/caste-dotazy-a-odpovedi));
  for items not subject to VAT it is our reading and **needs accountant sign-off**.

## Credit notes

- Create them from the invoice (*Create > Return / Credit Note*, over the API
  `erpnext.accounts.doctype.sales_invoice.sales_invoice.make_sales_return`): the rows are then linked to the original ones and
  keep their rate. Each credited item must have the rate of the original item; a row without the link (`sales_invoice_item`)
  must have a rate that is on the original invoice. If the original rate itself was wrong, credit the item at that rate and
  issue a new invoice.
- **Remarks** (`remarks`) must state the reason for the correction (§ 45 (1) g of the VAT Act); without it the credit note cannot
  be submitted. The order number ERPNext puts into empty Remarks is not a reason. A credit note with nothing but items outside
  VAT is no tax document and needs none. Credit notes submitted earlier are not affected.
- **Price reduction without returning goods, prices including VAT:** quantity **-1** and the reduction as the rate (112 CZK at
  12 % gives a base of 100 and VAT of 12). ERPNext also offers quantity 0, but does not take the VAT out of the price of such a
  row and would post 112 + 13.44, so it is refused. With prices excluding VAT quantity 0 works.
- **Discount on the total, credited in parts:** use *Additional Discount Percentage*; ERPNext then calculates the discount of
  each credit note. A credit note made from an invoice with a discount *amount* takes over the whole amount, so a partial one
  needs its share entered: by the net amounts of the items for a discount on Net Total, by the amounts including VAT for a
  discount on Grand Total. A share by the listed prices leaves a remainder, because the VAT rates differ.

## Printing

- *Czech Tax Invoice* prints the base and VAT of each rate. An invoice with nothing but items outside VAT (vouchers, or the
  supply type *Out of scope*) prints as *Faktura* or *Dobropis*, not as a tax document, without the base, VAT and DUZP.
- The seats of both parties come from *Company Address* and *Customer Address* on the invoice; over the API fill in
  `company_address` and `customer_address`, otherwise they may be missing (§ 29 (1) a, c of the VAT Act).
- Amounts and dates follow the site. For `12 345,60 Kč` and `18.12.2026` set Number Format `# ###,##` and Date Format
  `dd.mm.yyyy` in System Settings and *Show Currency Symbol on Right Side* on the Currency CZK.

## What is refused

- **0 % on a taxed invoice.** There is no such Czech rate, and zero does not say whether the supply is exempt (and on which
  line of the return) or not subject to VAT. Use Not Applicable, or a separate invoice with the matching supply type.
- A rate other than 21 or 12 (valid since 2024-01-01), or another tax account in the template.
- Item rates on other supply types. **Out of scope** accepts only templates without a rate.
- A tax row with *Dont Recompute Tax* (`dont_recompute_tax`): ERPNext then keeps no VAT per item, so the return would miss it.
- Two tax rows with the same account, e.g. 21 % and 0 %: the last one would set the rate of every item without a template.
- **Received invoices** are otherwise unchanged: one rate per document, prices without VAT.
