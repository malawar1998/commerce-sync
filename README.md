# CommerceSync

A backend portfolio project exploring multichannel commerce workflows: shared inventory, reliable order ingestion, and marketplace payout reconciliation. Built with Python, FastAPI and SQLite using synthetic order data and mock Amazon, Shopify and TikTok provider identifiers. **No real marketplace APIs, credentials, customer data or payments are used.**

![Tests](https://github.com/malawar1998/commerce-sync/actions/workflows/ci.yml/badge.svg)

## What it demonstrates

- Signed webhook ingestion with HMAC-SHA256 verification and strict payload validation.
- Idempotency at both event and order level, including conflict detection when identifiers are reused with different data.
- Atomic inventory reservations across simulated sales channels; concurrent orders cannot drive inventory below zero.
- Bounded retries for HTTP 429 and selected 5xx responses; honors a numeric retry delay (capped at 30 seconds) and uses exponential backoff otherwise.
- Payout reconciliation with integer-cent arithmetic, identifying missing payouts and mismatched amounts.
- REST API documentation, integration tests, a Dockerfile and GitHub Actions CI configuration.

## Architecture

```mermaid
flowchart LR
    A[Mock marketplace events] --> B[FastAPI webhook endpoint]
    B --> C[Signature and schema validation]
    C --> D[Transactional order processing]
    D --> E[(SQLite inventory, events, orders)]
    F[Admin API] --> E
    G[Mock payout records] --> F
    E --> H[Reconciliation report]
    I[Mock catalog transport] --> J[Bounded retry policy]
```

Order ingestion starts a SQLite `BEGIN IMMEDIATE` transaction before checking event identity. Order insertion, stock reservation and recording the event occur in the same transaction, so a database rollback cannot leave a partially reserved order. Repeated deliveries return the recorded outcome. A second event ID for the same order does not reserve stock again. Out-of-stock orders remain rejected in this demo; resubmission after restocking requires an explicit workflow not implemented here.

## Quick start (Windows PowerShell)

Python 3.12 or 3.13 is recommended. From the repository folder:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m scripts.demo
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

On Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
python -m scripts.demo
python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

Visit <http://127.0.0.1:8000/docs> for interactive API documentation. Use **Authorize** with the token `local-demo-admin`, or supply the `Authorization: Bearer local-demo-admin` header manually (e.g., curl). The demo uses an isolated temporary database, so it can be repeated without changing server data. `DEMO_OUTPUT.txt` contains an actual sample run.

### API examples

```bash
curl http://127.0.0.1:8000/health
curl -X PUT http://127.0.0.1:8000/inventory/SHOE-001 \
  -H 'Authorization: Bearer local-demo-admin' \
  -H 'Content-Type: application/json' -d '{"available":5}'
curl http://127.0.0.1:8000/inventory -H 'Authorization: Bearer local-demo-admin'
```

Webhook signatures use this demo-specific contract: `HMAC_SHA256(secret, provider + "." + raw_request_body)`, encoded as lowercase hexadecimal in `X-Signature`. See `scripts/demo.py` for a working example. This is not the authentication contract of any actual provider.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Process health |
| PUT | `/inventory/{sku}` | Set available quantity |
| GET | `/inventory` | List shared inventory |
| POST | `/webhooks/{provider}` | Process a signed synthetic order event |
| GET | `/orders` | Inspect reservations and rejected orders |
| PUT | `/payouts/{provider}/{order_id}` | Record synthetic payout |
| GET | `/reconciliation` | Report expected vs actual payouts |
| GET | `/mock/{provider}/catalog` | Demonstrate throttling and retry |

Except for health and signed webhooks, endpoints require a demo admin bearer token.

## Walkthrough

Run `python -m scripts.demo`. It seeds five items, reserves two for a Shopify order, replays the event, reserves two for an Amazon order, and rejects a TikTok order requesting two more. One item remains. It then records a payout of $87 against an expected $88 and reports the $1 discrepancy, along with an unrecorded payout for the other order. The mock catalog call succeeds on its second attempt after a synthetic HTTP 429 response.

## Tests

`python -m pytest -q` exercises 17 cases: reservation, duplicate delivery, duplicate order across event IDs, conflicting IDs, signature checks, validation, authorization, insufficient stock, concurrent inventory writes, provider scoping, reconciliation, unknown payouts, and retry policy. The development environment run is recorded in `TEST_RESULTS.txt`. GitHub Actions runs the same suite on pushes and pull requests after publication; remote CI has not run yet.

## Docker (optional)

```bash
docker build -t commerce-sync .
docker run --rm -p 127.0.0.1:8000:8000 commerce-sync
```

The image runs as a non-root user. The database is ephemeral unless you mount storage with appropriate write permissions. Docker build is provided but was not executed in the development environment.

## Configuration and limitations

| Environment variable | Local demonstration default |
|---|---|
| `DATABASE_PATH` | `data/commerce.db` |
| `WEBHOOK_SECRET` | `local-demo-webhook` |
| `ADMIN_TOKEN` | `local-demo-admin` |

Local defaults are deliberately public and **must not be used on an internet-facing service**. Before a production deployment, replace demo authentication, use provider-specific signature verification and timestamp/replay policies, use managed secrets and TLS, add proper telemetry, backups, migrations, load testing and durable queue/outbox processing. Shared stock is local only; no outbound marketplace inventory updates are implemented. The retry policy simulates upstream responses, not a distributed outbound rate limiter; the numeric retry delay is capped and there is no jitter. SQLite is appropriate for this small prototype, not an unqualified substitute for a production multi-writer database. Payout matching is simplified and does not support returns, currency conversion, chargebacks, partial payments or accounting ledger requirements. No AI service is required at runtime: inventory and money calculations are deterministic.

## Engineering notes

The main reliability decision is to protect the business invariant in the database transaction rather than relying on request timing or an in-memory lock. The concurrency test launches two requests that each need four of five items; precisely one succeeds. The replay test verifies the same order cannot decrement inventory twice. These are reproducible demonstration failure scenarios, not claims about historical production incidents.

This is a newly created AI-assisted portfolio starter. Review the code, run the tests yourself, and make any changes needed before presenting it as your own work. Do not describe it as a client production system or real marketplace integration.
