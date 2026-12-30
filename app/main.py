"""Local demonstration API. Only synthetic data and mock providers are supported."""
import hashlib
import hmac
import logging
import os
from typing import Literal
from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, model_validator, ValidationError
from app.store import Store, Conflict
from app.marketplace import Response, fetch_with_retry

Provider = Literal['amazon','shopify','tiktok']
logger = logging.getLogger('commerce_sync')

class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

class OrderEvent(StrictModel):
    event_id: str = Field(min_length=1,max_length=100)
    order_id: str = Field(min_length=1,max_length=100)
    sku: str = Field(min_length=1,max_length=80)
    quantity: int = Field(gt=0,le=10000)
    gross_cents: int = Field(ge=0,le=10**12)
    fee_cents: int = Field(ge=0,le=10**12)
    @model_validator(mode='after')
    def fees_within_gross(self):
        if self.fee_cents > self.gross_cents:
            raise ValueError('fee cannot exceed gross')
        return self

class Stock(StrictModel):
    available: int = Field(ge=0,le=10**9)

class Payout(StrictModel):
    paid_cents: int = Field(ge=0,le=10**12)

def create_app(db_path=None, webhook_secret=None, admin_token=None):
    secret = webhook_secret or os.environ.get('WEBHOOK_SECRET','local-demo-webhook')
    token = admin_token or os.environ.get('ADMIN_TOKEN','local-demo-admin')
    store = Store(db_path or os.environ.get('DATABASE_PATH','data/commerce.db'))
    api = FastAPI(title='CommerceSync',version='1.0.0',description='Synthetic marketplace integration demo. No real provider APIs or payments.')
    bearer = HTTPBearer(auto_error=False)
    def admin(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        supplied = credentials.credentials.encode() if credentials else b''
        if not hmac.compare_digest(supplied, token.encode()):
            raise HTTPException(401,'invalid admin token')

    @api.get('/health')
    def health():
        return {'status':'ok'}

    @api.put('/inventory/{sku}', dependencies=[Depends(admin)])
    def put_stock(sku: str, stock: Stock):
        if not 1 <= len(sku) <= 80:
            raise HTTPException(422,'invalid SKU')
        store.set_inventory(sku,stock.available)
        return {'sku':sku,'available':stock.available}

    @api.get('/inventory',dependencies=[Depends(admin)])
    def inventory():
        return store.inventory()

    @api.get('/orders',dependencies=[Depends(admin)])
    def orders():
        return store.orders()

    @api.post('/webhooks/{provider}')
    async def webhook(provider: Provider, request: Request):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>65536:
                raise HTTPException(413,'payload too large')
        signature=hmac.new(secret.encode(),provider.encode()+b'.'+raw,hashlib.sha256).hexdigest()
        if not hmac.compare_digest(request.headers.get('X-Signature','').encode(),signature.encode()):
            raise HTTPException(401,'invalid webhook signature')
        try:
            event=OrderEvent.model_validate_json(bytes(raw))
        except ValidationError:
            raise HTTPException(422,'invalid order event')
        digest=hashlib.sha256(event.model_dump_json().encode()).hexdigest()
        try:
            result=await run_in_threadpool(store.ingest,provider,event,digest)
        except Conflict as exc:
            raise HTTPException(409,str(exc))
        logger.info('order_event provider=%s outcome=%s duplicate=%s',provider,result['status'],result['duplicate'])
        return result

    @api.put('/payouts/{provider}/{order_id}',dependencies=[Depends(admin)])
    def payout(provider: Provider, order_id: str, payout: Payout):
        try:
            store.payout(provider,order_id,payout.paid_cents)
        except Conflict as exc:
            raise HTTPException(409,str(exc))
        return {'status':'recorded'}

    @api.get('/reconciliation',dependencies=[Depends(admin)])
    def reconciliation():
        return store.reconciliation()

    @api.get('/mock/{provider}/catalog',dependencies=[Depends(admin)])
    def mock_catalog(provider: Provider):
        # Deterministic demonstration of a throttled request followed by success.
        responses=iter([Response(429,{},0),Response(200,{'provider':provider,'skus':['SHOE-001'],'attempts':2})])
        return fetch_with_retry(lambda:next(responses))
    return api
