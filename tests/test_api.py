import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.marketplace import Response, UpstreamError, fetch_with_retry

HEADERS={'Authorization':'Bearer test-admin'}
SECRET=b'test-secret'

@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(str(tmp_path/'test.db'),SECRET.decode(),'test-admin')) as c:
        c.put('/inventory/SHOE-001',json={'available':5},headers=HEADERS).raise_for_status()
        yield c

def event(**changes):
    return dict(event_id='e1',order_id='o1',sku='SHOE-001',quantity=2,gross_cents=10000,fee_cents=1200,**{}) | changes

def send(client, provider='shopify', data=None, signature=None):
    raw=json.dumps(data if data is not None else event()).encode()
    sig=hmac.new(SECRET,provider.encode()+b'.'+raw,hashlib.sha256).hexdigest()
    return client.post(f'/webhooks/{provider}',content=raw,headers={'X-Signature':sig if signature is None else signature})

def stock(client):
    return client.get('/inventory',headers=HEADERS).json()[0]['available']

def test_reservation(client):
    assert send(client).json()=={'status':'reserved','duplicate':False}
    assert stock(client)==3

def test_replayed_event(client):
    send(client).raise_for_status()
    assert send(client).json()['duplicate'] is True
    assert stock(client)==3

def test_same_order_different_event(client):
    send(client).raise_for_status()
    assert send(client,data=event(event_id='e2')).json()['duplicate'] is True
    assert stock(client)==3

def test_event_conflict(client):
    send(client).raise_for_status()
    assert send(client,data=event(quantity=1)).status_code==409
    assert stock(client)==3

def test_order_conflict(client):
    send(client).raise_for_status()
    assert send(client,data=event(event_id='e2',quantity=1)).status_code==409
    assert stock(client)==3

def test_bad_signature(client):
    assert send(client,signature='wrong').status_code==401
    assert stock(client)==5

def test_validation(client):
    assert send(client,data=event(quantity=-1)).status_code==422
    assert send(client,data=event(fee_cents=20000)).status_code==422
    assert stock(client)==5

def test_admin_auth(client):
    assert client.get('/inventory').status_code==401
    assert client.put('/inventory/SHOE-001',json={'available':500}).status_code==401

def test_out_of_stock(client):
    assert send(client,data=event(quantity=6)).json()['status']=='out_of_stock'
    assert stock(client)==5

def test_concurrent_orders_do_not_oversell(client):
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(send,client,'shopify',event(event_id=f'e{i}',order_id=f'o{i}',quantity=4)) for i in range(2)]
        outcomes=[f.result().json()['status'] for f in futures]
    assert sorted(outcomes)==['out_of_stock','reserved']
    assert stock(client)==1

def test_cross_provider_order_ids(client):
    assert send(client,'amazon').json()['duplicate'] is False
    assert send(client,'tiktok').json()['duplicate'] is False
    assert stock(client)==1

def test_reconciliation(client):
    send(client).raise_for_status()
    url='/payouts/shopify/o1'
    report=lambda:client.get('/reconciliation',headers=HEADERS).json()[0]
    assert report()['status']=='missing'
    client.put(url,json={'paid_cents':8700},headers=HEADERS).raise_for_status()
    assert report()['difference_cents']==-100
    assert report()['status']=='mismatch'
    client.put(url,json={'paid_cents':8800},headers=HEADERS).raise_for_status()
    assert report()['status']=='matched'

def test_unknown_payout(client):
    assert client.put('/payouts/shopify/unknown',json={'paid_cents':10},headers=HEADERS).status_code==409

def test_mock_catalog(client):
    assert client.get('/mock/amazon/catalog',headers=HEADERS).json()['attempts']==2

def test_retry_after():
    replies=iter([Response(429,{},2),Response(503,{}),Response(200,{'ok':True})]); delays=[]
    assert fetch_with_retry(lambda:next(replies),sleep=delays.append)=={'ok':True}
    assert delays==[2,0.5]

def test_retry_exhaustion():
    delays=[]
    with pytest.raises(UpstreamError):
        fetch_with_retry(lambda:Response(503,{}),sleep=delays.append)
    assert len(delays)==2

def test_no_retry_for_unauthorized():
    delays=[]
    with pytest.raises(UpstreamError):
        fetch_with_retry(lambda:Response(401,{}),sleep=delays.append)
    assert not delays
