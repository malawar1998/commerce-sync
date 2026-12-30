"""Repeatable, local-only walkthrough using a temporary SQLite database."""
import hashlib
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from app.main import create_app


def main():
    with TemporaryDirectory() as directory:
        with TestClient(create_app(str(Path(directory)/'demo.db'),'demo-secret','demo-admin')) as client:
            headers={'Authorization':'Bearer demo-admin'}
            def show(label, response):
                response.raise_for_status()
                print(f'\n{label}:\n{json.dumps(response.json(),indent=2)}')
            def order(provider, event_id, order_id, quantity):
                raw=json.dumps(dict(event_id=event_id,order_id=order_id,sku='SHOE-001',quantity=quantity,gross_cents=10000,fee_cents=1200)).encode()
                signature=hmac.new(b'demo-secret',provider.encode()+b'.'+raw,hashlib.sha256).hexdigest()
                return client.post(f'/webhooks/{provider}',content=raw,headers={'X-Signature':signature})
            show('Initial stock',client.put('/inventory/SHOE-001',json={'available':5},headers=headers))
            show('Shopify order',order('shopify','event-1','order-1',2))
            show('Replay of same webhook',order('shopify','event-1','order-1',2))
            show('Amazon order',order('amazon','event-2','order-2',2))
            show('TikTok order: insufficient stock',order('tiktok','event-3','order-3',2))
            show('Remaining inventory',client.get('/inventory',headers=headers))
            show('Record underpaid payout',client.put('/payouts/shopify/order-1',json={'paid_cents':8700},headers=headers))
            show('Reconciliation',client.get('/reconciliation',headers=headers))
            show('Mock upstream retry',client.get('/mock/amazon/catalog',headers=headers))

if __name__=='__main__':
    main()
