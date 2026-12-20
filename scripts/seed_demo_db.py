"""Create data/demo/facts.db: a sample 'facts / ongoing work' database for demo mode."""

import sqlite3
import sys
from pathlib import Path

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data" / "demo" / "facts.db"
path.parent.mkdir(parents=True, exist_ok=True)
path.unlink(missing_ok=True)
db = sqlite3.connect(path)
db.executescript("""
CREATE TABLE known_issues (id INTEGER PRIMARY KEY, title TEXT, affected_product TEXT, status TEXT,
                           customer_message TEXT, eta TEXT, updated_at TEXT);
CREATE TABLE shipping_delays (id INTEGER PRIMARY KEY, carrier TEXT, region TEXT, delay_days INTEGER,
                              reason TEXT, active INTEGER, updated_at TEXT);
CREATE TABLE account_notes (id INTEGER PRIMARY KEY, email TEXT, note TEXT, created_at TEXT);

INSERT INTO known_issues VALUES
 (1, 'TrailLite 2 Tent backorder', 'TrailLite 2 Tent', 'open',
  'Our supplier shipment arrived late; backordered tents ship as soon as stock lands.', '2026-12-28', '2026-12-15'),
 (2, 'Checkout coupon error', 'website', 'resolved', 'Fixed on 2026-12-05.', NULL, '2026-12-05');
INSERT INTO shipping_delays VALUES
 (1, 'UPS', 'US Midwest', 2, 'Winter storms', 1, '2026-12-18');
INSERT INTO account_notes VALUES
 (1, 'anna.k@example.com', 'Called on 2026-12-16 asking how to cancel Gear Club; was sent the account-page link.', '2026-12-16');
""")
db.commit()
db.close()
print(f"wrote {path}")
