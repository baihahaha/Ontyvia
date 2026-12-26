"""Creates the local ride, food and payment systems with fictional data."""

import sqlite3

import duckdb


def seed(data_dir):
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in ("ride.db", "food.duckdb", "payments.db"):
        (data_dir / name).unlink(missing_ok=True)
    for name, script in {"ride.db": """
        CREATE TABLE users (user_id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE drivers (driver_id TEXT PRIMARY KEY, name TEXT NOT NULL, is_free INTEGER NOT NULL);
        CREATE TABLE rides (ride_id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(user_id),
          driver_id TEXT REFERENCES drivers(driver_id), requested_at TEXT NOT NULL, status TEXT NOT NULL,
          pickup TEXT NOT NULL, destination TEXT NOT NULL);
        INSERT INTO users VALUES ('U-1','Priya Nair'),('U-2','Jonas Berg');
        INSERT INTO drivers VALUES ('D-1','Omar Haddad',0),('D-2','Mei Lin',1),('D-3','Paul Weber',0);
        INSERT INTO rides VALUES ('R-1','U-1','D-1','2026-12-01T08:00:00Z','driving','Main Station','Airport'),
          ('R-2','U-2','D-3','2026-11-30T21:00:00Z','done','Harbor','Old Town');
        """, "payments.db": """
        CREATE TABLE payments (id TEXT PRIMARY KEY, order_ref TEXT NOT NULL, amount NUMERIC NOT NULL);
        CREATE TABLE refunds (id TEXT PRIMARY KEY, payment_id TEXT NOT NULL REFERENCES payments(id),
          amount NUMERIC NOT NULL, at TEXT NOT NULL, request_key TEXT UNIQUE);
        INSERT INTO payments VALUES ('PM-1','R-1','42.00'),('PM-2','R-2','18.50'),('PM-3','F-1','30.00');
        INSERT INTO refunds VALUES ('RF-1','PM-3','5.00','2026-12-02T10:00:00Z',NULL);
        """}.items():
        db = sqlite3.connect(data_dir / name)
        db.executescript(script)
        db.close()
    with duckdb.connect(str(data_dir / "food.duckdb")) as db:
        db.execute("CREATE TABLE eaters (eater_id INTEGER PRIMARY KEY, tier VARCHAR)")
        db.execute("INSERT INTO eaters VALUES (501, 'gold')")
        db.execute("CREATE TABLE orders (order_id VARCHAR PRIMARY KEY, eater_id INTEGER, created TIMESTAMP, "
                   "state VARCHAR, restaurant VARCHAR, dishes VARCHAR[])")
        db.execute("INSERT INTO orders VALUES ('F-1', 501, '2026-12-01 19:00:00', 'completed', 'Saffron House', "
                   "['dal', 'naan'])")


def seed_links(links):
    links.add("food-users", "U-1", "501", origin="account-merge")
