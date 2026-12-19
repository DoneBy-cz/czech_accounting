"""Concurrency check: N processes import the same received invoice and the same bank statement at once.

Expected result: exactly one Purchase Invoice and one Bank Transaction. Run inside the bench
(backend container) against a test site, never production:

    cd ~/frappe-bench && env/bin/python apps/czech_accounting/scripts/concurrency_check.py <site> 8

It creates its own Czech test company (czech_accounting.testing.new_czech_company), so it does not
touch existing data. Exit code 1 when a duplicate appears.
"""
import hashlib
import json
import multiprocessing as mp
import os
import sys
import time

SITE, N = sys.argv[1], int(sys.argv[2])
TAG = f"C{int(time.time()) % 100000}"
SITES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "sites")


def connect():
    import frappe

    os.chdir(SITES)
    frappe.init(site=SITE, sites_path=".")
    frappe.connect()
    frappe.set_user("Administrator")
    return frappe


def worker(start, queue, info):
    frappe = connect()
    from czech_accounting.api import import_received_invoice
    from czech_accounting.bank.statement_import import import_statement

    while time.time() < start:
        time.sleep(0.001)
    out = {}
    for key, call in (("invoice", lambda: import_received_invoice(json.dumps(info["invoice"]))),
                      ("statement", lambda: import_statement(info["bank_account"], "c.csv", info["csv"].encode())["created"])):
        try:
            out[key] = call()
            frappe.db.commit()
        except Exception as e:  # noqa: BLE001 - report any failure of a worker
            frappe.db.rollback()
            out[key] = f"ERROR {type(e).__name__}: {str(e)[:120]}"
    queue.put(out)
    frappe.destroy()


def main():
    frappe = connect()
    from czech_accounting.testing import account, new_czech_company, supplier

    company = new_czech_company(TAG)
    vendor = supplier(f"Concurrency supplier {TAG}", f"CZ{TAG}")
    bank = f"Bank {TAG}"
    frappe.get_doc({"doctype": "Bank", "bank_name": bank}).insert(ignore_permissions=True)
    bank_account = frappe.get_doc({"doctype": "Bank Account", "account_name": f"Account {TAG}", "bank": bank, "company": company,
                                   "account": account(company, "221001"), "iban": "CZ6508000000192000145399",
                                   "is_company_account": 1}).insert(ignore_permissions=True).name
    frappe.db.commit()
    print("db:", frappe.db.db_type, "| company:", company)
    frappe.destroy()
    info = {"bank_account": bank_account, "csv": f"Datum;Částka;Měna;ID transakce\n17.10.2026;-33,00;CZK;{TAG}\n",
            "invoice": {"company": company, "supplier": vendor, "bill_no": TAG, "bill_date": "2026-10-14", "currency": "CZK",
                        "vat_supply_type": "Domestic", "vat_rate": 21, "duzp": "2026-10-14", "date_received": "2026-10-14",
                        "file_sha256": hashlib.sha256(TAG.encode()).hexdigest(),
                        "items": [{"description": "Služba", "amount": 100, "account": "518"}]}}
    ctx = mp.get_context("fork")  # Python 3.14 defaults to forkserver, which fails inside the container
    queue, start = ctx.Queue(), time.time() + 4
    processes = [ctx.Process(target=worker, args=(start, queue, info)) for _ in range(N)]
    for p in processes:
        p.start()
    for p in processes:
        p.join()
    for _ in processes:
        print(queue.get())
    frappe = connect()
    invoices = frappe.db.count("Purchase Invoice", {"bill_no": TAG, "docstatus": ["<", 2]})
    transactions = frappe.db.count("Bank Transaction", {"transaction_id": TAG, "docstatus": ["<", 2]})
    print("purchase invoices:", invoices, "| bank transactions:", transactions)
    sys.exit(0 if (invoices, transactions) == (1, 1) else 1)


if __name__ == "__main__":
    main()
