"""Creates the local source systems with fictional data."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import duckdb

CUSTOMERS = [  # number, kind, name, email, birth date, country, registration number
    (1001, "P", "Lena Hoffmann", "lena@example.com", "1984-03-12", "DE", None),
    (1002, "P", "Tomas Rivera", "tomas@example.com", "1990-11-02", "ES", None),
    (1003, "O", "Northwind Trading GmbH", None, None, "DE", "HRB-55120"),
    (1004, "P", "Aiko Tanaka", "aiko@example.com", "1975-07-30", "JP", None),
    (1005, "O", "Blue Harbor Shipping Ltd", None, None, "GB", "GB-778812"),
]
ACCOUNTS = [
    ("A-2001", "CUR", "EUR", "15230.50", "2015-04-01"), ("A-2002", "SAV", "EUR", "88000.00", "2016-09-15"),
    ("A-2003", "CUR", "EUR", "2310.75", "2019-01-20"), ("A-2004", "CUR", "EUR", "430500.00", "2012-06-11"),
    ("A-2005", "INV", "JPY", "9100000.00", "2018-02-28"), ("A-2006", "CUR", "GBP", "76210.10", "2020-10-05"),
]
HOLDERS = [(1001, "A-2001", "1.0"), (1001, "A-2002", "0.5"), (1002, "A-2002", "0.5"), (1002, "A-2003", "1.0"),
           (1003, "A-2004", "1.0"), (1004, "A-2005", "1.0"), (1005, "A-2006", "1.0")]
TRANSACTIONS = [
    ("T-3001", "A-2001", "120.00", "EUR", "2026-11-02 09:15:00", "City Grocer", "DE", "card"),
    ("T-3002", "A-2001", "14500.00", "EUR", "2026-11-05 13:40:00", "Orion Export Co", "IR", "wire"),
    ("T-3003", "A-2001", "9900.00", "EUR", "2026-11-06 10:05:00", "Orion Export Co", "IR", "wire"),
    ("T-3004", "A-2003", "55.20", "EUR", "2026-11-07 18:22:00", "Cinema Lux", "ES", "card"),
    ("T-3005", "A-2004", "250000.00", "EUR", "2026-11-09 08:00:00", "Steelworks AG", "AT", "wire"),
    ("T-3006", "A-2004", "31000.00", "EUR", "2026-11-12 16:45:00", "Damascus Metals", "SY", "wire"),
    ("T-3007", "A-2006", "1200.00", "GBP", "2026-11-14 11:30:00", "Port Authority", "GB", "online"),
    ("T-3008", "A-2002", "500.00", "EUR", "2026-11-20 12:00:00", "Own transfer", "DE", "online"),
]
CONTACTS = [(88213, "affluent", 2, "RM-7"), (88214, "mass", 1, "RM-2"), (88215, "corporate", 3, "RM-1"),
            (88216, "private", 3, "RM-7"), (88217, "corporate", 2, "RM-1")]
# Blue Harbor's match was only guessed, so it waits for a person to confirm it.
LINKS = [("C-1001", 88213, True), ("C-1002", 88214, True), ("C-1003", 88215, True), ("C-1004", 88216, True),
         ("C-1005", 88217, False)]


def seed(data_dir: Path):
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in ("core_banking.db", "crm.db", "lake.duckdb", "risk_system.db", "investment_system.db", "disputes.db"):
        (data_dir / name).unlink(missing_ok=True)

    def sqlite(name, script, **rows):
        db = sqlite3.connect(data_dir / name)
        db.executescript(script)
        for table, values in rows.items():
            db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(values[0]))})", values)
        db.commit()
        db.close()

    sqlite("core_banking.db", """
        CREATE TABLE customers (cust_no INTEGER PRIMARY KEY, cust_kind TEXT NOT NULL, full_name TEXT NOT NULL,
          email TEXT, birth_date TEXT, country TEXT, reg_no TEXT);
        CREATE TABLE accounts (acct_no TEXT PRIMARY KEY, acct_type TEXT NOT NULL, currency TEXT NOT NULL,
          balance NUMERIC NOT NULL, opened_on TEXT NOT NULL);
        CREATE TABLE account_holders (cust_no INTEGER NOT NULL REFERENCES customers(cust_no),
          acct_no TEXT NOT NULL REFERENCES accounts(acct_no), share NUMERIC, PRIMARY KEY (cust_no, acct_no));""",
           customers=CUSTOMERS, accounts=ACCOUNTS, account_holders=HOLDERS)
    sqlite("crm.db", """
        CREATE TABLE contacts (contact_id INTEGER PRIMARY KEY, segment TEXT, risk_appetite INTEGER,
          relationship_manager TEXT);""", contacts=CONTACTS)
    sqlite("risk_system.db", """
        CREATE TABLE cases (case_no TEXT PRIMARY KEY, customer_id TEXT NOT NULL, reason TEXT NOT NULL,
          status TEXT NOT NULL, opened_at TEXT NOT NULL);
        CREATE TABLE case_transactions (case_no TEXT NOT NULL REFERENCES cases(case_no), txn_id TEXT NOT NULL);
        CREATE TABLE requests (request_key TEXT PRIMARY KEY, case_no TEXT NOT NULL);""",
           cases=[("RC-0001", "C-1003", "Payment to a sanctioned region", "investigating", "2026-11-13T09:00:00+00:00"),
                  ("RC-0002", "C-1002", "Unusual card use", "closed", "2026-08-01T09:00:00+00:00")],
           case_transactions=[("RC-0001", "T-3006")])
    sqlite("investment_system.db", """
        CREATE TABLE products (code TEXT PRIMARY KEY, name TEXT NOT NULL, risk_level TEXT NOT NULL);
        CREATE TABLE orders (order_no TEXT PRIMARY KEY, customer_id TEXT NOT NULL,
          product_code TEXT NOT NULL REFERENCES products(code), amount NUMERIC NOT NULL, status TEXT NOT NULL,
          request_key TEXT UNIQUE);""",
           products=[("BOND-1", "Euro Government Bond Fund", "low"), ("MIX-1", "Balanced Fund", "medium"),
                     ("EM-1", "Emerging Markets Equity", "high")],
           orders=[("IO-0001", "C-1004", "EM-1", "250000", "executed", None)])
    # Deliberately not modeled: the AI engineering demo discovers this domain.
    sqlite("disputes.db", """
        CREATE TABLE merchants (merchant_no TEXT PRIMARY KEY, trading_name TEXT NOT NULL, country TEXT);
        CREATE TABLE disputes (dispute_no TEXT PRIMARY KEY, txn_ref TEXT NOT NULL,
          merchant_no TEXT REFERENCES merchants(merchant_no), disputed_amount NUMERIC NOT NULL,
          status TEXT NOT NULL, opened_at TEXT NOT NULL, contact_email TEXT);""",
           merchants=[("M-10", "City Grocer", "DE"), ("M-11", "Cinema Lux", "ES")],
           disputes=[("DP-1", "T-3001", "M-10", "120.00", "OPEN", "2026-11-10T10:00:00Z", "lena@example.com"),
                     ("DP-2", "T-3004", "M-11", "55.20", "WON", "2026-11-11T09:30:00Z", "tomas@example.com"),
                     ("DP-3", "T-3007", None, "1200.00", "OPEN", "2026-11-18T15:12:00Z", None)])
    with duckdb.connect(str(data_dir / "lake.duckdb")) as db:
        db.execute("""CREATE TABLE transactions (txn_id VARCHAR PRIMARY KEY, acct_no VARCHAR NOT NULL,
            amount DECIMAL(18,2) NOT NULL, currency VARCHAR NOT NULL, booked_at TIMESTAMP NOT NULL,
            counterparty VARCHAR, cp_country VARCHAR, channel VARCHAR)""")
        db.executemany("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?)", TRANSACTIONS)


def seed_links(links):
    for business_key, contact, confirmed in LINKS:
        links.add("crm-customers", business_key, str(contact), origin="crm-migration", confirmed=confirmed)
