# Copyright (c) 2026, DoneBy s.r.o. and contributors
# For license information, see license.txt
"""Statement import into Bank Transaction and the permission boundaries of the import and VAT report."""
import json
from decimal import Decimal as D

import frappe
from frappe.tests import IntegrationTestCase

from czech_accounting.bank.samples import CAMT_02, CAMT_08
from czech_accounting.bank.statement_import import import_statement
from czech_accounting.testing import account, customer, new_czech_company, purchase_invoice, sales_invoice, supplier


class StatementTestCase(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tag = frappe.generate_hash(length=6).upper()
        cls.company = new_czech_company(cls.tag)
        bank = f"Banka {cls.tag}"
        if not frappe.db.exists("Bank", bank):
            frappe.get_doc({"doctype": "Bank", "bank_name": bank}).insert(ignore_permissions=True)
        # The samples carry this IBAN; each run has its own company, so the account is new each run.
        cls.bank_account = frappe.get_doc({"doctype": "Bank Account", "account_name": f"Běžný účet {cls.tag}", "bank": bank,
                                           "company": cls.company, "account": account(cls.company, "221001"),
                                           "iban": "CZ6508000000192000145399", "is_company_account": 1}).insert(ignore_permissions=True).name
        frappe.db.commit()  # noqa

    def count(self):
        return frappe.db.count("Bank Transaction", {"bank_account": self.bank_account, "docstatus": 1})

    def assertRejected(self, function, fragment="", exc=frappe.ValidationError):
        frappe.db.savepoint("rejected")
        try:
            with self.assertRaises(exc) as ctx:
                function()
            self.assertIn(fragment.lower(), str(ctx.exception).lower())
        finally:
            frappe.db.rollback(save_point="rejected")


class TestStatementImport(StatementTestCase):
    def test_csv_import_is_idempotent_and_suggests_invoices(self):
        zk = customer(f"Odberatel B {self.tag}")
        invoice = sales_invoice(self.company, zk, "2026-10-02", 5000, "Domestic", duzp="2026-09-30")
        csv = ("Datum;Částka;Měna;Variabilní symbol;Protiúčet;Název protiúčtu;Zpráva;ID transakce\n"
               f"12.10.2026;6 050,00;CZK;{invoice.cz_variable_symbol};123456789/0800;Odběratel;Úhrada faktury;B-{self.tag}-1\n"
               f"13.10.2026;-1 234,50;CZK;;987654321/0100;Dodavatel;Poplatek;B-{self.tag}-2\n"
               f"14.10.2026;-100,00;CZK;;;;Kávovar {self.tag};\n"
               f"14.10.2026;-100,00;CZK;;;;Kávovar {self.tag};\n").encode()
        before = self.count()
        r1 = import_statement(self.bank_account, "v.csv", csv)
        self.assertEqual((r1["read"], r1["created"], r1["skipped"], self.count() - before), (4, 4, 0, 4))
        self.assertEqual([m["invoices"][0]["invoice"] for m in r1["matches"]], [invoice.name])
        r2 = import_statement(self.bank_account, "v.csv", csv)
        self.assertEqual((r2["created"], r2["skipped"], self.count() - before), (0, 4, 4))
        r3 = import_statement(self.bank_account, "v2.csv", csv + f"15.10.2026;-50,00;CZK;;;;Nový;B-{self.tag}-3\n".encode())
        self.assertEqual((r3["read"], r3["created"], self.count() - before), (5, 1, 5))
        self.assertRejected(lambda: import_statement(self.bank_account, "bad.csv", csv + b"16.10.2026;x;CZK;;;;Bad;T-4\n"), "amount")
        self.assertEqual(self.count() - before, 5)

    def test_camt_import(self):
        c1 = import_statement(self.bank_account, "v.xml", CAMT_02)
        c2 = import_statement(self.bank_account, "v.xml", CAMT_02)
        self.assertEqual((c1["created"], c2["created"]), (2, 0))
        saved = {t: frappe.db.get_value("Bank Transaction", {"transaction_id": t, "bank_account": self.bank_account},
                                        ["date", "deposit", "withdrawal", "cz_variable_symbol"]) for t in ("C-1", "D-1")}
        self.assertEqual({t: (str(d), D(str(a)), D(str(w)), vs or "") for t, (d, a, w, vs) in saved.items()},
                         {"C-1": ("2026-10-20", D("826.45"), D(0), "42"), "D-1": ("2026-10-21", D(0), D(100), "")})
        import_statement(self.bank_account, "v08.xml", CAMT_08)
        saved8 = {t: frappe.db.get_value("Bank Transaction", {"transaction_id": t, "bank_account": self.bank_account},
                                         ["date", "bank_party_name", "deposit", "withdrawal"]) for t in ("E-1", "E-2")}
        self.assertEqual({t: (str(d), n, D(str(a)), D(str(w))) for t, (d, n, a, w) in saved8.items()},
                         {"E-1": ("2026-10-20", "Odběratel", D("826.45"), D(0)), "E-2": ("2026-10-22", "Dodavatel", D(0), D(100))})

    def test_rejected_camt_variants_add_nothing(self):
        fresh = CAMT_08.replace(b"E-1", b"X-1").replace(b"E-2", b"X-2")
        before = self.count()
        self.assertRejected(lambda: import_statement(self.bank_account, "c.xml",
                                                     fresh.replace(b"CZ6508000000192000145399", b"CZ0000000000000000000000")),
                            "another bank account")
        self.assertRejected(lambda: import_statement(self.bank_account, "c.xml",
                                                     fresh.replace(b"<CdtDbtInd>CRDT</CdtDbtInd><Sts>", b"<Sts>", 1)), "CdtDbtInd")
        self.assertRejected(lambda: import_statement(self.bank_account, "c.xml", fresh.replace(b"<Cd>BOOK</Cd>", b"<Cd>PDNG</Cd>")),
                            "no booked entry")
        self.assertRejected(lambda: import_statement(self.bank_account, "c.xml", fresh.replace(b">826.45<", b">-826.45<")),
                            "positive decimal")
        self.assertRejected(lambda: import_statement(self.bank_account, "c.csv", "Datum;Částka;Měna\n15.10.2026;1,234;CZK\n".encode()),
                            "ambiguous")
        self.assertEqual(self.count(), before)
        partial = import_statement(self.bank_account, "c.xml", fresh.replace(b"<Cd>BOOK</Cd>", b"<Cd>PDNG</Cd>", 1))
        self.assertEqual((partial["created"], self.count()), (1, before + 1))

    def test_same_payment_written_differently_is_not_imported_twice(self):
        import_statement(self.bank_account, "a.csv", f"Datum;Částka;Měna;Zpráva\n15.10.2026;-100,00;CZK;{self.tag}\n".encode())
        after_first = self.count()
        r = import_statement(self.bank_account, "b.csv", f"Datum;Částka;Měna;Zpráva\n15.10.2026;-100;CZK;{self.tag}\n".encode())
        self.assertEqual((r["created"], self.count()), (0, after_first))

    def test_desk_method_imports_uploaded_file(self):
        from czech_accounting.api import import_bank_statement

        file = frappe.get_doc({"doctype": "File", "file_name": f"vypis-{self.tag}.csv", "is_private": 1,
                               "content": f"Datum;Částka;Měna;ID transakce\n17.10.2026;-75,00;CZK;API-{self.tag}\n".encode()}
                              ).insert(ignore_permissions=True)
        a1 = import_bank_statement(self.bank_account, file.file_url)
        a2 = import_bank_statement(self.bank_account, file.file_url)
        self.assertEqual((a1["created"], a2["created"]), (1, 0))


class TestPermissions(StatementTestCase):
    """A user gets nothing beyond their permissions; duplicate messages never reveal records the user may not read."""

    def as_user(self, user, function):
        def call():
            frappe.set_user(user)
            try:
                return function()
            finally:
                frappe.set_user("Administrator")
        return call

    def user(self, email, roles):
        if not frappe.db.exists("User", email):
            frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0,
                            "roles": [{"role": r} for r in roles]}).insert(ignore_permissions=True)
        return email

    def test_user_without_roles_gets_nothing(self):
        from czech_accounting.api import import_received_invoice
        from czech_accounting.czech_accounting.report.radky_priznani_dph import radky_priznani_dph as report

        nobody = self.user(f"bez-roli-{self.tag.lower()}@example.com", [])
        cz = supplier(f"Dodavatel P {self.tag}", f"CZ6{self.tag}")
        self.assertRejected(self.as_user(nobody, lambda: report.documents(self.company, "2026-10")), "", frappe.PermissionError)
        self.assertRejected(self.as_user(nobody, lambda: import_received_invoice(json.dumps({
            "company": self.company, "supplier": cz, "bill_no": "P1", "bill_date": "2026-10-14", "items": []}))), "",
            frappe.PermissionError)
        self.assertRejected(self.as_user(nobody, lambda: import_statement(self.bank_account, "v.csv", b"x")), "", frappe.PermissionError)

    def test_accountant_limited_to_other_records(self):
        from czech_accounting.api import import_received_invoice
        from czech_accounting.czech_accounting.report.radky_priznani_dph import radky_priznani_dph as report

        accountant = self.user(f"ucetni-{self.tag.lower()}@example.com", ["Accounts User"])
        cz = supplier(f"Dodavatel A {self.tag}", f"CZ7{self.tag}")
        purchase_invoice(self.company, cz, f"{self.tag}-A1", "2026-10-05", 100, "Domestic", received="2026-10-05")
        before = self.count()
        ok = self.as_user(accountant, lambda: import_statement(
            self.bank_account, "u.csv", f"Datum;Částka;Měna;ID transakce\n18.10.2026;-5,00;CZK;U-{self.tag}\n".encode()))()
        self.assertEqual((ok["created"], self.count()), (1, before + 1))

        def restrict(doctype, value):
            frappe.get_doc({"doctype": "User Permission", "user": accountant, "allow": doctype, "for_value": value}
                           ).insert(ignore_permissions=True)
            frappe.clear_cache(user=accountant)

        other_account = frappe.get_doc({"doctype": "Bank Account", "account_name": f"Jiný účet {self.tag}", "bank": f"Banka {self.tag}",
                                        "company": self.company, "is_company_account": 0}).insert(ignore_permissions=True).name
        restrict("Bank Account", other_account)
        self.assertRejected(self.as_user(accountant, lambda: import_statement(self.bank_account, "u.csv", b"x")), "",
                            frappe.PermissionError)
        restrict("Supplier", supplier(f"Jiny dodavatel {self.tag}", f"CZ9{self.tag}"))
        self.assertRejected(self.as_user(accountant, lambda: import_received_invoice(json.dumps({
            "company": self.company, "supplier": cz, "bill_no": f"{self.tag}-P2", "bill_date": "2026-10-14",
            "items": [{"description": "x", "amount": 1}]}))), "", frappe.PermissionError)
        self.assertRejected(self.as_user(accountant, lambda: report.documents(self.company, "2026-10")), "incomplete",
                            frappe.PermissionError)
        frappe.db.delete("User Permission", {"user": accountant})
        frappe.clear_cache(user=accountant)

    def test_duplicate_messages_do_not_reveal_unreadable_records(self):
        role = f"Zapis {self.tag}"
        if not frappe.db.exists("Role", role):
            frappe.get_doc({"doctype": "Role", "role_name": role}).insert(ignore_permissions=True)
            for doctype in ("Purchase Invoice", "Bank Transaction"):
                frappe.get_doc({"doctype": "Custom DocPerm", "parent": doctype, "parenttype": "DocType", "parentfield": "permissions",
                                "role": role, "permlevel": 0, "read": 0, "create": 1, "write": 1, "submit": 1}).insert(ignore_permissions=True)
            for doctype in ("Account", "Supplier"):  # masters ERPNext needs to even insert the documents
                frappe.get_doc({"doctype": "Custom DocPerm", "parent": doctype, "parenttype": "DocType", "parentfield": "permissions",
                                "role": role, "permlevel": 0, "read": 1}).insert(ignore_permissions=True)
            frappe.clear_cache()
        writer = self.user(f"zapisovatel-{self.tag.lower()}@example.com", [role])
        cz = supplier(f"Dodavatel W {self.tag}", f"CZ0{self.tag}")
        theirs = purchase_invoice(self.company, cz, f"{self.tag}-W1", "2026-10-05", 100, "Domestic", received="2026-10-05")
        import_statement(self.bank_account, "w.csv", f"Datum;Částka;Měna;ID transakce\n18.10.2026;-7,00;CZK;W-{self.tag}\n".encode())
        tx, tx_hash, tx_date = frappe.db.get_value("Bank Transaction", {"transaction_id": f"W-{self.tag}"},
                                                   ["name", "cz_transaction_hash", "date"])
        self.assertEqual((frappe.has_permission("Purchase Invoice", "create", user=writer),
                          frappe.has_permission("Purchase Invoice", "read", theirs.name, user=writer),
                          frappe.has_permission("Bank Transaction", "read", tx, user=writer),
                          frappe.has_permission("Bank Account", "read", self.bank_account, user=writer)), (True, False, False, False))

        def error_text(function):
            frappe.db.savepoint("error_text")
            try:
                self.as_user(writer, function)()
            except Exception as e:  # noqa: BLE001 - the text of any rejection matters here
                return str(e)
            finally:
                frappe.db.rollback(save_point="error_text")
            return ""

        invoice_error = error_text(lambda: purchase_invoice(self.company, cz, f"{self.tag}-W1", "2026-10-05", 100, "Domestic",
                                                            received="2026-10-05", submit=False))
        self.assertEqual(("already recorded" in invoice_error, theirs.name in invoice_error), (True, False))
        tx_error = error_text(lambda: frappe.get_doc({"doctype": "Bank Transaction", "date": tx_date, "bank_account": self.bank_account,
                                                      "company": self.company, "currency": "CZK", "deposit": 1,
                                                      "cz_transaction_hash": tx_hash}).insert())
        self.assertEqual(("already imported" in tx_error, tx in tx_error), (True, False))
        self.assertRejected(self.as_user(writer, lambda: import_statement(
            self.bank_account, "s.csv", f"Datum;Částka;Měna;ID transakce\n19.10.2026;-3,00;CZK;S-{self.tag}\n".encode())), "",
            frappe.PermissionError)
