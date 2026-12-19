"""Fix the PDP (self-assessed) purchase tax templates created before 0.0.2.

They added (debited) the output VAT 343.200 and deducted (credited) the input VAT 343.100. A
purchase "Add" row is a debit, so the sides were swapped: input VAT must be debited and output VAT
credited. Swap the two accounts on every template whose Add row posts to 343.200. Submitted
invoices are not changed; check any self-assessed purchase posted with the old template.
"""
import frappe


def execute():
    for name in frappe.get_all("Purchase Taxes and Charges Template", filters={"title": ["like", "PDP %"]}, pluck="name"):
        doc = frappe.get_doc("Purchase Taxes and Charges Template", name)
        numbers = {row.add_deduct_tax: frappe.db.get_value("Account", row.account_head, "account_number") for row in doc.taxes}
        if numbers.get("Add") != "343.200" or numbers.get("Deduct") != "343.100":
            continue
        add = next(r for r in doc.taxes if r.add_deduct_tax == "Add")
        deduct = next(r for r in doc.taxes if r.add_deduct_tax == "Deduct")
        add.account_head, deduct.account_head = deduct.account_head, add.account_head
        add.description, deduct.description = deduct.description, add.description
        doc.save(ignore_permissions=True)
