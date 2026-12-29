CREATE TABLE prd (prd_cd TEXT PRIMARY KEY, prd_nm TEXT NOT NULL, ann_fee_amt NUMERIC NOT NULL);
CREATE TABLE brnch (brnch_no TEXT PRIMARY KEY, city TEXT NOT NULL);
CREATE TABLE crd (crd_no TEXT PRIMARY KEY, cust_no TEXT NOT NULL, prd_cd TEXT NOT NULL REFERENCES prd(prd_cd),
  brnch_no TEXT REFERENCES brnch(brnch_no), crd_status TEXT NOT NULL, exp_dt TEXT NOT NULL, lmt_amt NUMERIC NOT NULL);
-- The link to crd is not declared, although every value is a card number.
CREATE TABLE lmt_chg (chg_no TEXT PRIMARY KEY, crd_no TEXT NOT NULL, old_amt NUMERIC NOT NULL, new_amt NUMERIC NOT NULL,
  chg_at TEXT NOT NULL);
CREATE TABLE auth_req (auth_no TEXT PRIMARY KEY, crd_no TEXT NOT NULL REFERENCES crd(crd_no), req_amt NUMERIC NOT NULL,
  ccy TEXT NOT NULL, req_at TEXT NOT NULL, resp_type TEXT NOT NULL);
-- A card can change its product, so the key has two parts.
CREATE TABLE crd_prd_hist (crd_no TEXT NOT NULL REFERENCES crd(crd_no), valid_from TEXT NOT NULL,
  prd_cd TEXT NOT NULL REFERENCES prd(prd_cd), PRIMARY KEY (crd_no, valid_from));
INSERT INTO prd VALUES ('CL','Classic','0'),('GD','Gold','89');
INSERT INTO brnch VALUES ('B-01','Hamburg'),('B-02','Bilbao');
INSERT INTO crd VALUES ('CD-501','C-1001','CL','B-01','A','2028-05-31','2000'),('CD-502','C-1002','GD',NULL,'A','2027-11-30','8000'),
  ('CD-503','C-1002','CL','B-02','B','2026-02-28','500'),('CD-504','C-1003','GD','B-01','A','2029-01-31','25000');
INSERT INTO lmt_chg VALUES ('LC-1','CD-501','1000','2000','2026-03-01T09:00:00Z'),('LC-2','CD-502','5000','8000','2026-06-11T14:20:00Z'),
  ('LC-3','CD-504','20000','25000','2026-09-02T08:15:00Z');
INSERT INTO auth_req VALUES ('AR-1','CD-501','35.90','EUR','2026-11-02T09:14:00Z','00'),('AR-2','CD-502','412.00','EUR','2026-11-03T19:40:00Z','00'),
  ('AR-3','CD-503','12.00','EUR','2026-11-03T20:01:00Z','05');
INSERT INTO crd_prd_hist VALUES ('CD-501','2023-05-01','CL'),('CD-502','2022-11-01','CL'),('CD-502','2024-01-15','GD');
