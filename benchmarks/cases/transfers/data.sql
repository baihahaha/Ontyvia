CREATE TABLE beneficiaries (beneficiary_no TEXT PRIMARY KEY, name TEXT NOT NULL, added_on TEXT NOT NULL, customer_no TEXT NOT NULL);
CREATE TABLE transfer_orders (order_no TEXT PRIMARY KEY, customer_no TEXT NOT NULL,
  beneficiary_no TEXT NOT NULL REFERENCES beneficiaries(beneficiary_no), amount NUMERIC NOT NULL, currency TEXT NOT NULL,
  received_at TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE limit_exemptions (exemption_no TEXT PRIMARY KEY, customer_no TEXT NOT NULL, valid_until TEXT NOT NULL);
INSERT INTO beneficiaries VALUES ('BN-1','Orion Export Co','2026-10-20','C-1001'),('BN-2','Steelworks AG','2025-01-15','C-1003'),
  ('BN-3','Port Authority','2026-11-01','C-1002');
INSERT INTO transfer_orders VALUES ('TO-1','C-1001','BN-1','9900.00','EUR','2026-11-06T10:01:00Z','executed'),
  ('TO-2','C-1003','BN-2','250000.00','EUR','2026-11-09T07:55:00Z','released'),('TO-3','C-1002','BN-3','1200.00','EUR','2026-11-14T11:20:00Z','held');
INSERT INTO limit_exemptions VALUES ('EX-1','C-1003','2027-03-31'),('EX-2','C-1004','2026-12-31');
