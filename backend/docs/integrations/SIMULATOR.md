# The simulated lending system

`tests/provider_simulator.py` is a stand-in for an LMS or core banking system, made for testing the LOS's side of an integration. It answers over REST/JSON and SOAP/XML for all 24 configuration categories, and it can be told to fail in each of the usual ways.

**It is test infrastructure and nothing more.**

- It is nobody's product. It isn't FLEXCUBE or any other LMS, and it doesn't follow any vendor's specification. Its addresses (`/sim/v1/…`, `/sim/soap`), its SOAP namespace (`urn:example:los-simulator`), its operations (`GetProducts`, `GetProduct`, `GetCollateralTypes`, `GetCollateralType`, `GetRules`, `GetRule`) and every figure in its catalogue were made up for it.
- It holds no customer or institutional data. The catalogue is generated from a fixed seed: product 101 "Salary Advance", plus "Simulated product 102" onwards, three collateral types and one set of institution rules.
- A test that passes against it shows that the LOS does its part. It says nothing about whether a real system would work. That is [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md) and [ISSUES.md](ISSUES.md) I-1.
- It never reaches production:
  - it lives under `backend/tests/`, which the production image deletes (`deploy/docker/Dockerfile`: `rm -rf parity tests …`);
  - nothing outside `tests/` imports it;
  - it listens only on `127.0.0.1`, and a production LOS refuses `http` addresses and private hosts that aren't listed ([SECURITY.md §6](SECURITY.md#6-the-audits-list-of-attacks)).

## 1. What it answers

| Protocol | Request | Answer |
|---|---|---|
| REST | `GET /sim/v1/{products\|collateral\|rules}?page=&size=&updatedSince=` | `{"data": {"items": [...]}, "meta": {"total": n, "page": p}}` |
| REST | `GET /sim/v1/{place}/{id}` | `{"data": {...}}`, or 404 |
| REST | `GET /sim/v1/ping` | the connection test |
| REST | `POST /sim/oauth/token` | OAuth 2.0 client credentials, when `require_oauth` is set |
| SOAP 1.1 | `POST /sim/soap`, operation `GetProducts`, `GetCollateralTypes` or `GetRules`, with `page`, `size` and `updatedSince` elements | `<{op}Response><items><item>…</item></items><total>n</total></{op}Response>` |
| SOAP 1.1 | `POST /sim/soap`, operation `GetProduct`, `GetCollateralType` or `GetRule`, with an `id` element | `<{op}Response><item>…</item></{op}Response>`, or a SOAP fault |
| SOAP | `GET /sim/soap?wsdl` | a placeholder `definitions` element, for the connection test |

Each record carries the fields that the tests' mappings read for every category: `pricing.rate`, `limits`, `months`, `charges`, `terms`, `late`, `grace`, `cover`, `valuation`, `restructure` and the rest (`tests/integration_case.py` `FIELDS`). Each also has `updatedAt`, which is how changes-only requests are answered. `rest_mapping(category)` and `soap_mapping(category)` give a mapping that reads it.

## 2. What a test can make it do

| Behaviour | How | What the LOS should do (tested) |
|---|---|---|
| Sign-in succeeds or fails | `require_bearer(token)`, `require_basic(user, password)`, `require_header(name, value)`, `require_oauth(client_id, secret)` | A wrong credential is `not_authorised`, and nothing is retrieved |
| Pagination | Always, by `page` and `size` | Every page is read, and the total is checked |
| Changes only | `change(place, id, **fields)` gives a new revision with the time it changed | An incremental run asks with `updatedSince` and receives only what changed |
| A product changes | `change("products", "101", pricing={"rate": "2.75"})` | A pending version, offered only once a second person approves |
| A product is discontinued | `discontinue(place, id)` (status `CLOSED`), or `remove(place, id)` | Stops being offered at once, without waiting for approval |
| A product is added | `add(place, entry)` | A new record, to be matched or set aside |
| Duplicate records | `fail("duplicates")` | The record named twice isn't used. The run is `partial` |
| Malformed answers | `fail("malformed")` | `failed`, `unexpected_answer`, nothing written |
| An unexpected format | `fail("unexpected_format")` (an HTML page) | The same |
| Slow answers | `fail("slow", seconds=0.3)` | Succeeds within the connection's read timeout |
| Timeouts | `fail("timeout", seconds=3)` (longer than the read timeout) | `retrying`, `timeout` |
| Unavailable | `fail("unavailable")` (503) | `retrying`, `provider_error` |
| Rate limiting | `fail("rate_limited")` (429, `Retry-After: 30`) | `retrying`, `provider_busy`, not before 30 seconds |
| Partial answers | `fail("partial")` (it states a total larger than it sends) | `retrying`, `incomplete_answer`, nothing written |
| Unauthorised midway | `fail("unauthorised")` | `failed`, `not_authorised` |

`fail(how, times=n, from_page=p)` limits a fault to `n` requests, starting from page `p` of a list. `mend()` ends it.

## 3. Where it is used

`tests/test_integrations_simulator.py` takes configuration through its whole life against it:

- signing in with a wrong credential and then the right one, by bearer token and by OAuth 2.0;
- all 24 categories over REST, page by page;
- a catalogue over REST: retrieve, match, set aside what the LOS doesn't offer, approve, switch, then a change of price filed for approval and offered once approved, one record retrieved alone, and a product discontinued;
- a catalogue over SOAP: pagination, changes only, and one record;
- each of the nine faults: what was in force doesn't move, a failed run files nothing, and the same run, or a new one, takes the change once the system recovers.

## 4. Running it

**In the test suite** (locally or in CI), with the slot's database and Redis:

```bash
cd backend
.venv/Scripts/python -m pytest tests/test_integrations_simulator.py -q
```

CI needs nothing more than the rest of the Django suite: PostgreSQL and Redis. The simulator starts on a free port on `127.0.0.1` and stops with the test.

**On its own**, to try a mapping by hand against a development LOS:

```bash
cd backend
.venv/Scripts/python -m tests.provider_simulator --port 8765 --token a-test-token --products 25
# {"rest": "http://127.0.0.1:8765/sim/v1/products", "soap": "http://127.0.0.1:8765/sim/soap", "test": "http://127.0.0.1:8765/sim/v1/ping"}
```

A development LOS reaches it only if `127.0.0.1` is in `LOS_INTEGRATION_PRIVATE_HOSTS`, and only outside production, because `http` is refused there. Stop it with Ctrl+C.
