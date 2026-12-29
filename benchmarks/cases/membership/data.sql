CREATE TABLE plans (plan_code TEXT PRIMARY KEY, name TEXT NOT NULL, monthly_price NUMERIC NOT NULL, max_screens INTEGER NOT NULL);
CREATE TABLE households (household_no TEXT PRIMARY KEY, postal_code TEXT NOT NULL);
CREATE TABLE members (member_id TEXT PRIMARY KEY, joined_on TEXT NOT NULL, status TEXT NOT NULL, paused_on TEXT,
  plan_code TEXT NOT NULL REFERENCES plans(plan_code), household_no TEXT REFERENCES households(household_no));
INSERT INTO plans VALUES ('S','Solo','9.99',1),('F','Family','17.99',4);
INSERT INTO households VALUES ('H-1','20095'),('H-2','48001');
INSERT INTO members VALUES ('MB-1','2024-02-01','active',NULL,'F','H-1'),('MB-2','2025-07-19','paused','2026-12-01','F','H-1'),
  ('MB-3','2023-10-05','cancelled',NULL,'S',NULL),('MB-4','2026-04-30','active',NULL,'S','H-2');
