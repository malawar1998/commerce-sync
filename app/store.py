"""SQLite-backed transactional inventory and webhook processing."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory (
 sku TEXT PRIMARY KEY, available INTEGER NOT NULL CHECK(available >= 0));
CREATE TABLE IF NOT EXISTS events (
 provider TEXT NOT NULL, event_id TEXT NOT NULL, digest TEXT NOT NULL,
 outcome TEXT NOT NULL, PRIMARY KEY(provider,event_id));
CREATE TABLE IF NOT EXISTS orders (
 provider TEXT NOT NULL, order_id TEXT NOT NULL, sku TEXT NOT NULL,
 quantity INTEGER NOT NULL CHECK(quantity > 0), gross_cents INTEGER NOT NULL,
 fee_cents INTEGER NOT NULL, status TEXT NOT NULL,
 PRIMARY KEY(provider,order_id));
CREATE TABLE IF NOT EXISTS payouts (
 provider TEXT NOT NULL, order_id TEXT NOT NULL, paid_cents INTEGER NOT NULL,
 PRIMARY KEY(provider,order_id), FOREIGN KEY(provider,order_id) REFERENCES orders(provider,order_id));
"""

class Conflict(Exception):
    pass

class Store:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def set_inventory(self, sku, available):
        with self.connect() as db:
            db.execute('INSERT INTO inventory VALUES (?,?) ON CONFLICT(sku) DO UPDATE SET available=excluded.available', (sku,available))

    def inventory(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT * FROM inventory ORDER BY sku')]

    def orders(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT * FROM orders ORDER BY provider,order_id')]

    def ingest(self, provider, event, digest):
        # Serialize writers before checking event IDs and reserving stock.
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            seen = db.execute('SELECT digest,outcome FROM events WHERE provider=? AND event_id=?', (provider,event.event_id)).fetchone()
            if seen:
                if seen['digest'] != digest:
                    raise Conflict('event ID reused with different payload')
                return {'status':seen['outcome'], 'duplicate':True}
            existing = db.execute('SELECT * FROM orders WHERE provider=? AND order_id=?', (provider,event.order_id)).fetchone()
            details = (event.sku,event.quantity,event.gross_cents,event.fee_cents)
            if existing:
                if tuple(existing[k] for k in ('sku','quantity','gross_cents','fee_cents')) != details:
                    raise Conflict('order ID reused with different details')
                outcome = existing['status']
            else:
                updated = db.execute('UPDATE inventory SET available=available-? WHERE sku=? AND available>=?', (event.quantity,event.sku,event.quantity))
                outcome = 'reserved' if updated.rowcount else 'out_of_stock'
                db.execute('INSERT INTO orders VALUES (?,?,?,?,?,?,?)', (provider,event.order_id,*details,outcome))
            db.execute('INSERT INTO events VALUES (?,?,?,?)', (provider,event.event_id,digest,outcome))
            return {'status':outcome,'duplicate':bool(existing)}

    def payout(self, provider, order_id, paid_cents):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            order = db.execute('SELECT status FROM orders WHERE provider=? AND order_id=?',(provider,order_id)).fetchone()
            if not order or order['status'] != 'reserved':
                raise Conflict('payout requires a reserved order')
            db.execute('INSERT INTO payouts VALUES (?,?,?) ON CONFLICT(provider,order_id) DO UPDATE SET paid_cents=excluded.paid_cents',(provider,order_id,paid_cents))

    def reconciliation(self):
        with self.connect() as db:
            rows = db.execute('''SELECT o.provider,o.order_id,o.gross_cents-o.fee_cents AS expected_cents,p.paid_cents
              FROM orders o LEFT JOIN payouts p ON o.provider=p.provider AND o.order_id=p.order_id
              WHERE o.status='reserved' ORDER BY o.provider,o.order_id''')
            result=[]
            for r in rows:
                item=dict(r)
                paid=item['paid_cents']
                item['difference_cents']=None if paid is None else paid-item['expected_cents']
                item['status']='missing' if paid is None else ('matched' if item['difference_cents']==0 else 'mismatch')
                result.append(item)
            return result
