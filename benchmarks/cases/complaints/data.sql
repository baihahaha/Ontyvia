CREATE TABLE complaints (ticket_no TEXT PRIMARY KEY, user_id TEXT NOT NULL, order_ref TEXT, category TEXT NOT NULL,
  severity INTEGER NOT NULL, reported_at TEXT NOT NULL);
CREATE TABLE complaint_messages (msg_no TEXT PRIMARY KEY, ticket_no TEXT NOT NULL REFERENCES complaints(ticket_no),
  body TEXT NOT NULL, sent_at TEXT NOT NULL);
CREATE TABLE vouchers (voucher_code TEXT PRIMARY KEY, ticket_no TEXT NOT NULL UNIQUE REFERENCES complaints(ticket_no),
  value NUMERIC NOT NULL, expires_on TEXT NOT NULL);
INSERT INTO complaints VALUES ('CT-1','U-1','R-1','late',2,'2026-12-01T09:00:00Z'),('CT-2','U-1','F-1','damaged',3,'2026-12-01T20:10:00Z'),
  ('CT-3','U-2','R-2','safety',5,'2026-12-01T07:45:00Z'),('CT-4','U-2',NULL,'other',1,'2026-12-03T12:00:00Z');
INSERT INTO complaint_messages VALUES ('MS-1','CT-1','The driver came 20 minutes late.','2026-12-01T09:01:00Z'),
  ('MS-2','CT-1','We are sorry to hear that.','2026-12-01T09:30:00Z'),('MS-3','CT-2','The box was open.','2026-12-01T20:11:00Z');
INSERT INTO vouchers VALUES ('V-77','CT-1','5.00','2027-06-30'),('V-78','CT-2','10.00','2027-06-30');
