app_name = "czech_accounting"
app_title = "Czech Accounting"
app_publisher = "Hleb Tkachenko"
app_description = "Czech accounting extension for ERPNext"
app_email = "afframe@hapd.cz"
app_license = "mit"

# ERPNext is a hard dependency: this app extends its accounting engine and must
# never be installed on a site that does not have ERPNext.
required_apps = ["erpnext"]

# Fixtures owned by this app. Export with:
#   bench --site <site> export-fixtures --app czech_accounting
# Stream 1 pre-declares the doctypes all three streams use so Streams 2 and 3 only drop
# fixture JSON files and never edit this list. Module-scoped doctypes filter by module;
# module-less ERPNext doctypes filter by a "CZ-" name prefix (use that prefix for Czech records).
fixtures = [
    {"dt": "Custom Field", "filters": [["module", "=", "Czech Accounting"]]},
    {"dt": "Property Setter", "filters": [["module", "=", "Czech Accounting"]]},
    {"dt": "Print Format", "filters": [["module", "=", "Czech Accounting"]]},
    {"dt": "Account Category", "filters": [["name", "like", "CZ-%"]]},
    {"dt": "Financial Report Template", "filters": [["name", "like", "CZ-%"]]},
    {"dt": "Asset Category", "filters": [["name", "like", "CZ-%"]]},
    {"dt": "Finance Book", "filters": [["name", "like", "CZ-%"]]},
]

# Integration tests start from a fresh site: complete the wizard and provision a Czech test company.
before_tests = "czech_accounting.testing.before_tests"

# Stream 2 — boundary validation on the invoice agendas (require DUZP on VAT
# documents; warn on reverse-charge / supply-type mismatch).
doc_events = {
    "Sales Invoice": {
        "before_validate": "czech_accounting.vat.invoices.before_validate_sales_invoice",
        "validate": [
            "czech_accounting.doc_events.validate_sales_invoice",
            "czech_accounting.vat.invoices.validate_sales_invoice",
        ],
        "before_submit": "czech_accounting.vat.invoices.before_submit_invoice",
    },
    "Purchase Invoice": {
        "before_validate": "czech_accounting.vat.invoices.before_validate_purchase_invoice",
        "validate": [
            "czech_accounting.doc_events.validate_purchase_invoice",
            "czech_accounting.vat.invoices.validate_purchase_invoice",
        ],
        "before_submit": "czech_accounting.vat.invoices.before_submit_invoice",
    },
    "Payment Entry": {"before_validate": "czech_accounting.vat.invoices.before_validate_payment_entry"},
    "Bank Transaction": {"validate": "czech_accounting.bank.statement_import.validate_bank_transaction"},
    # After the asset is submitted (and ERPNext has built its straight-line schedules), replace
    # the CZ-Daňové odpisy schedule with statutory § 31/§ 32 amounts, after the commit.
    "Asset": {"on_submit": "czech_accounting.assets.cz_ads.apply_after_submit"},
}

doctype_js = {
    "Bank Account": "public/js/bank_account.js",
    "Customer": "public/js/party_ares.js",
    "Supplier": "public/js/party_ares.js",
}

# ČNB exchange rates as Currency Exchange records (czech_accounting.integrations.cnb). ČNB publishes
# after 14:30 on business days; cron runs in the site's system timezone (Europe/Prague expected).
# The daily run at midnight is the safety net: it stores the last publication if the afternoon run
# failed. Both are idempotent.
scheduler_events = {
    "cron": {"45 14 * * 1-5": ["czech_accounting.integrations.cnb.store_today"]},
    "daily": ["czech_accounting.integrations.cnb.store_today"],
}

# QR Platba (SPAYD) on the Czech Tax Invoice print format.
jinja = {
    "methods": [
        "czech_accounting.qr_payment.invoice_qr",
        "czech_accounting.qr_payment.invoice_amount_due",
        "czech_accounting.printing.company_logo",
        "czech_accounting.printing.invoice_bank_details",
        "czech_accounting.printing.item_vat_rate",
        "czech_accounting.printing.vat_breakdown",
        "czech_accounting.printing.total_rounding",
        "czech_accounting.printing.correction_reason",
        "czech_accounting.printing.is_tax_document",
        "czech_accounting.printing.print_accent_color",
        "czech_accounting.printing.print_font_css",
    ]
}
