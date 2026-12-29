CREATE TABLE card_schemes (scheme_code TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE merchants (merchant_no TEXT PRIMARY KEY, trading_name TEXT NOT NULL);
CREATE TABLE disputes (dispute_no TEXT PRIMARY KEY, txn_ref TEXT NOT NULL UNIQUE,
  merchant_no TEXT REFERENCES merchants(merchant_no), scheme_code TEXT NOT NULL REFERENCES card_schemes(scheme_code),
  disputed_amt NUMERIC NOT NULL, opened_on TEXT NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE dispute_evidence (file_no TEXT PRIMARY KEY, dispute_no TEXT NOT NULL REFERENCES disputes(dispute_no),
  doc_type TEXT NOT NULL, received_at TEXT NOT NULL);
INSERT INTO card_schemes VALUES ('VI','Visa'),('MC','Mastercard');
INSERT INTO merchants VALUES ('M-10','City Grocer'),('M-11','Cinema Lux'),('M-12','Port Authority');
INSERT INTO disputes VALUES
  ('DP-1','T-3001','M-10','VI','120.00','2026-11-10','Goods not received','OPEN'),
  ('DP-2','T-3004','M-11','MC','55.20','2026-11-11','Charged twice','WON'),
  ('DP-3','T-3007',NULL,'VI','1200.00','2026-11-18','Not recognized','UNDER_REVIEW'),
  ('DP-4','T-3008','M-12','MC','250.00','2026-11-25','Wrong amount','WITHDRAWN');
INSERT INTO dispute_evidence VALUES ('EF-1','DP-1','receipt','2026-11-10T10:00:00Z'),
  ('EF-2','DP-1','email','2026-11-12T08:30:00Z'),('EF-3','DP-2','receipt','2026-11-11T09:30:00Z');
