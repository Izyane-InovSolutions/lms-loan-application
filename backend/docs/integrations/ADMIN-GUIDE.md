# Administration guide

How an administrator connects the LOS to another system and makes a category of configuration come from it, through the API. Every step below is an operation in `contract/openapi.integrations.yaml`, which has the full request and answer of each. Paths start with `/api/v1`. There are no pages for this yet.

Two people are needed throughout: a **maker** proposes and a **checker** approves. Both need the right permission ([§8](#8-who-may-do-what)).

## 1. Before anything else

1. **Have the other system's specification.** You need its address, how it authenticates, where its products and rules are, and what its fields mean. Without these, don't connect it. See [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md).
2. **Ask whoever runs the server** to list the host in `LOS_INTEGRATION_PRIVATE_HOSTS` if it is on a private network ([OPERATIONS.md](OPERATIONS.md#settings)). Administrators can't do this themselves.
3. **Make sure Django answers every route.** A switch is refused otherwise, because Node knows nothing of this.
4. **Decide the governance** (§7), especially who other than administrators may do what.

`GET /integrations/catalogue` lists the categories, adapters, transforms, rounding and date formats, and the permissions.

## 2. A connection

```http
POST /integrations/connections
{"key": "lms", "name": "The LMS", "adapter": "rest_json", "systemType": "lms", "environment": "uat",
 "baseUrl": "https://lms.example.com/api", "testPath": "/v1/ping", "authType": "bearer",
 "capabilities": ["loan_products", "interest_rates"], "limits": {"readTimeoutMs": 10000, "requestsPerMinute": 60}}
```

- `key` and `adapter` can never change. A connection is never deleted, only taken out of service.
- `authType` is `none`, `basic` (with `authSettings.username`), `bearer`, `api_key` (with `authSettings.header`) or `oauth2_client_credentials` (with `authSettings.tokenUrl`, `clientId`, and optionally `scope` and `clientAuth: body`). A client certificate (mTLS) can be added to any of them.
- `limits` overrides the defaults: connect 5 s, read 30 s, 3 attempts, backoff 500 ms, 60 requests a minute, 5,120 KB an answer, 200 pages, 5,000 records, a circuit that opens for 300 s after 5 failures. Each has its least and most (`providers/http.py` `LIMITS`).
- `headers` are plain headers that are sent each time. A header that looks like a credential is refused: send it with the credentials.

Then the credentials, which are encrypted and never shown again:

```http
PUT /integrations/connections/{id}/credentials
{"token": "…"}        or {"password": "…"}, {"apiKey": "…"}, {"clientSecret": "…"},
                      {"clientCertificate": "-----BEGIN CERTIFICATE…", "clientKey": "…", "clientKeyPassword": "…"},
                      {"headers": {"X-Signature": "…"}}
```

An answer says only which credentials are set. Sending `null` for one clears it. **Changing the scheme, host or port clears every credential**, and changing the token address clears the client secret and the certificate. Enter them again after a move.

Test it, then propose putting it into service:

```http
POST /integrations/connections/{id}/test                       → {"ok": true, "detail": "It answered 200.", …}
POST /integrations/connections/{id}/activation  {"active": true, "reason": "Tested against UAT"}   → a change
```

The checker approves the change (§6). They can't be anybody who edited the connection since it was last in service. Changing anything but its name, limits or capabilities takes it out of service again until it is tested and approved. What was retrieved before stays in use meanwhile. To take it out of service: `{"active": false, "reason": "…"}`, which applies at once.

## 3. A mapping for each category

A mapping says what to ask for, where the records are, and which of their fields become which of ours. There is no code in it, only paths and named transforms.

```http
PUT /integrations/connections/{id}/mappings/interest_rates
{"request": {"path": "/v1/products", "records": "data.items",
             "pagination": {"style": "page", "parameter": "page", "sizeParameter": "size", "size": 100, "total": "meta.total"},
             "since": {"parameter": "updatedSince", "format": "iso"},
             "single": {"path": "/v1/products/{externalId}", "records": "data"}},
 "record": {"id": "id", "code": "code", "label": "title", "version": "rev", "status": "state", "discontinued": ["CLOSED"],
            "effectiveFrom": "validFrom", "effectiveTo": "validTo"},
 "fields": [{"target": "interestRate", "source": "pricing.rate", "transform": "percent_to_fraction"},
            {"target": "interestBasis", "constant": "month"}]}
```

- **`request`** for REST: `method` (`GET`, or `POST` only to a path whose last part reads, such as `/products/search`), `path`, `params`, `body` (a POST only), `records` (where the list is), `pagination` (`none`, `page`, `offset` or `cursor`, with `total` where the answer says how many there are), `since` for incremental runs and `single` for one record. For SOAP, see [PROVIDER-ONBOARDING.md §4](PROVIDER-ONBOARDING.md#4-soap).
- **`record`**: where its identifier, code, label, version, status and effective dates are, which status values mean it is closed, and `dateFormat` if the dates aren't ISO.
- **`fields`**: one line for each of our fields. A line has `target` and either `source` (a path such as `pricing.rate`, `charges[code=FAC].value` or `months[0]`) or `constant`. It can also have `default` (used when the value is empty), `transform` (one of the 15 the catalogue lists), `values` (their words as ours: every word that can come has to be listed) and `round: "half_up"`. Without `round`, a value with more decimal places than ours makes the record invalid. Nothing is rounded silently.
- The categories and their fields are in `GET /integrations/catalogue`. Required fields have to be mapped.

Each save is a new draft. Try it, then publish it:

```http
POST /integrations/connections/{id}/mappings/interest_rates/preview   {"records": [{…a sample record…}]}
POST /integrations/connections/{id}/mappings/interest_rates/preview   {}     ← asks the system itself for one page
POST /integrations/connections/{id}/mappings/interest_rates/publication   {"reason": "Tried against UAT"}   → a change
```

The preview shows what each record becomes and why any is invalid. A published mapping replaces the one before when the change is approved. A run that was retrieving with the one before writes nothing, and is tried again with the new one.

## 4. Retrieving

```http
POST /integrations/syncs  {"connectionId": "…", "category": "interest_rates", "kind": "full", "requestKey": "rates-2026-12-18"}
GET  /integrations/syncs/{id}?pageSize=200    ← the run, its counts and what it found for each record
POST /integrations/syncs/{id}/cancellation
```

- `kind` is `full`, `incremental` (needs `request.since` and an earlier full run) or `single` (with `externalId`, and needs `request.single`).
- `requestKey` is optional. The same key gives back the same run, however often it is sent.
- A run refuses an empty list, or one where more than the category's `maxLossShare` (20 %) would leave at once. Someone with `integrations.approve` can send `"acceptLosses": true` if the change is real.
- A run that fails is tried again after 1, 2, 4 and 8 minutes. Refused credentials, a missing path and a mapping problem aren't retried.

## 5. Matching and approving

Each record has to be matched to one of ours before it can be used: to an existing product id, to a collateral type key, or to a new product that only the other system has.

```http
GET  /integrations/records?category=loan_products&matched=no      ← or yes, or ignored; also status, syncStatus, internalKey, q
POST /integrations/records/{id}/match   {"internalKey": "personal"}
POST /integrations/records/{id}/match   {"newProduct": "school-fees"}      ← loan_products only
POST /integrations/records/{id}/match   {"ignored": true, "reason": "Not sold here"}
```

Records in other categories of the same connection with the same code follow the match. Moving a record that already has an approved version is a change for a second person.

New and changed versions wait for approval, unless the category's policy is `activation: automatic`:

```http
GET  /integrations/versions?category=interest_rates     ← each with what changed from the version before
POST /integrations/versions/decisions  {"versionIds": ["…", "…"], "decision": "approve", "note": "Compared with the price list"}
```

Approving them is all or nothing. Neither the person who started the run that brought a version nor the author of its mapping can approve it. Approving doesn't make a category external: it is what the category will use once it is switched (§6).

## 6. Switching a category, and back

First ask what it would do. Nothing changes by asking:

```http
POST /integrations/sources/assessment
{"categories": ["loan_products", "interest_rates", "amount_limits", "tenures", "fees", "debt_service_ratios"],
 "connectionId": "…", "policy": {"maxAgeMinutes": 1440, "whenUnavailable": "suspend", "internalRecords": "withdraw"}}
```

The answer has every check (blocking or not), the products that would be offered or stop being offered, and how many cases would be pinned. The blocking checks are:

- Django answers every route.
- A live LOS uses a production connection.
- The connection is in service and tested.
- For each category:
  - the connection's capabilities include it;
  - it has a published mapping;
  - it has a full run with that mapping, without a bad record, within `maxAgeMinutes`;
  - every record is matched or set aside;
  - every record has an approved version, and none is waiting;
  - no conflict is open.
- At least one product would still be offered.

Then propose it, and the checker decides:

```http
POST /integrations/sources/changes  {…the same…, "reason": "Moving pricing to the LMS"}       → a change
POST /integrations/changes/{id}/decision   {"decision": "approve", "note": "Assessment read"}
```

Every check runs again when it is approved. In the same transaction, every case not yet pinned is pinned to what was in force before.

**The policy of a category:**

| Name | Values (default first) | Means |
|---|---|---|
| `ownership` | `external_read_only`, `local_override` | Whether a value of ours may stand in for theirs |
| `overridableFields` | `null`, or a list such as `["interestRate"]` | With `local_override`, which of the category's fields ours may replace. `null` is any of them. Another field is refused with 409 `not_overridable`. A narrower list is refused while an override of a field it leaves out is in use, both when it is proposed and when it is decided |
| `activation` | `approval_required`, `automatic` | Whether a new version waits for a person |
| `conflicts` | `manual`, `external_wins`, `local_wins` | What happens when their value moves under our override |
| `whenUnavailable` | `suspend`, `use_internal` | When what they said is too old: stop offering it, or use Settings' value. `use_internal` is the only fallback, and it must be approved like any policy |
| `internalRecords` | `withdraw`, `keep` | Whether a product only Settings has is still offered |
| `maxAgeMinutes` | none (5 to a year) | How long what they said may go unconfirmed |
| `syncEveryMinutes` | none (5 to 30 days) | The schedule. Without it, somebody starts each run |
| `fullEveryHours` | 24 | How often a scheduled run is full rather than incremental |
| `missingAfter` | none (2 to 100) | After how many complete lists in a row a missing record is discontinued |
| `maxLossShare` | 20 | The share that may leave at once, in percent |

To change a policy later: `PUT /integrations/sources/{category}/policy {"policy": {…}, "reason": "…"}`, a change. A policy that restricts more (suspend instead of fallback, a shorter age) applies at once, and one that allows more needs approval. To stop using a category for a while: `POST /integrations/sources/{category}/suspension {"suspended": true, "reason": "…"}`. To go back to the source before: `POST /integrations/sources/{category}/rollback {"reason": "…"}`, a change. Rolling back doesn't touch cases already filed.

## 7. Overrides, conflicts and the rules about changes

- **An override** uses a value of ours for one field of one record, with a reason and optionally an expiry. It needs the category's `ownership: local_override`, and a second person: `POST /integrations/records/{id}/overrides {"field": "interestRate", "value": "0.02", "reason": "Staff rate", "expiresAt": "2027-01-31T00:00:00Z"}`. When their value moves under it, a **conflict** opens. It is settled with `POST /integrations/conflicts/{id}/resolution {"resolution": "keep_ours" | "use_theirs" | "keep_both", "note": "…"}`, again by a second person. Ending one early: `POST /integrations/overrides/{id}/withdrawal`.
- **Values of our own** for a category no setting holds (penalties, grace periods, insurance, terms and conditions…): `PUT /integrations/internal-records/{category}/{productId} {"values": {…}, "reason": "…"}`, approved by a second person. These are recorded and shown (`GET /products/{id}/configuration`), not calculated with.
- **Governance:** `GET /integrations/governance`, and `PUT` with a reason, approved by another administrator. It says which areas need a second person (`approvals`), which roles hold which integration permissions (`access`), and whether a submitted case `keep`s its configuration or follows today's until approval (`applications.submitted`). It also says whether cases follow Settings while everything is internal (`applications.internalConfiguration`), how often a failure is repeated to people (`notifications.repeatHours`), and how long run details are kept (`history.itemDays`).

## 8. Who may do what

| Permission | Allows |
|---|---|
| `integrations.view` | Reading everything: connections (without secrets), mappings, records, versions, changes, history, health |
| `integrations.manage` | Creating and changing connections, mappings, matches, sources, policies and overrides, and proposing changes |
| `integrations.sync` | Starting and cancelling synchronisations |
| `integrations.approve` | Approving or rejecting what somebody else proposed, and accepting losses |

Administrators hold all four. Another role holds what `access` gives it, and any grant includes `view`. Nobody approves their own proposal. A deployment with a single administrator can't approve anything until it grants a second person ([DECISIONS.md D-2](DECISIONS.md#d-2-a-second-person-always)). Cases are amended by those who may work and decide cases, not by these permissions:

```http
GET  /applications/{id}/configuration                     ← what the case is worked from, its history, and how it differs from today's
POST /applications/{id}/configuration/amendments  {"reason": "The customer asked for the new terms"}   ← by whoever holds the case
```

## 9. Watching it

`GET /integrations/health` gives one status (`ok`, `attention` or `failing`) and, for each connection and category:

- the circuit breaker's state and recent failures;
- the last success and its age;
- stale records and the next run due;
- whether the scheduler is running;
- what is waiting: versions to approve, changes to decide, conflicts, records to match, invalid records;
- each product that isn't offered, and why.

It shows no address, answer or credential. `GET /integrations/products/{id}` shows one product with the source of each category and its history.
