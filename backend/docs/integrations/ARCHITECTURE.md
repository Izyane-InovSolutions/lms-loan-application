# Architecture

How configuration from other systems is built: the layers, the 14 tables, and what happens in each of the main flows. The reasons behind each choice are in [DECISIONS.md](DECISIONS.md).

## 1. Layers

```mermaid
flowchart TB
    subgraph API["Endpoints (integrations/routes.py): check permission, read input, call one service"]
    end
    subgraph Services["Services"]
        connections[connections.py] --- mappings[mappings.py] --- sources[sources.py]
        records[records.py] --- versions[versions.py] --- changes[changes.py]
        sync[sync.py] --- snapshots[snapshots.py] --- governance[governance.py]
    end
    subgraph Core["Configuration in force (effective.py)"]
    end
    subgraph Providers["providers/: Adapter interface, registry, guarded HTTP"]
        rest[rest_json.py] --- soap[soap_xml.py]
        tx[transactions.py: refuses everything]
    end
    API --> Services
    Services --> Core
    sync --> Providers
    connections --> Providers
    mappings --> Providers
    Core --> Settings[(Settings store)]
    Core --> Tables[(the 14 tables)]
    Callers["applications/, workflow/, ai/: every reader of products and collateral"] --> Core
```

- **Endpoints are thin.** Each one checks one of the four permissions (`governance.require`), validates its body with a strict serializer (unknown keys are refused), calls one service and returns what a selector describes.
- **Services hold the rules.** Each change that needs a second person goes through `changes.propose` and `changes.decide`. The proposal holds what will be done (`payload`) and what was there before, and the decision applies it in one transaction.
- **The configuration in force is computed at read time.** `effective.Configuration()` builds products and the collateral catalogue from Settings with `applications/products.py`, as before, then lays over the approved versions of every external category. It never writes to Settings, and it never calls another system.
- **Only three services reach the providers.** Synchronisation retrieves, the connection test asks once, and the mapping preview tries a draft against a live answer. No request from an applicant or an officer does.
- **The core knows no vendor.** `sync.py` asks the registry for the connection's adapter and calls `pages()`. The adapters live in `providers/` and are named in `settings.LOS_INTEGRATION_ADAPTERS`.

## 2. The adapter interface

```python
class Adapter:                       # integrations/providers/base.py
    key, label                       # "rest_json", "REST (JSON)"
    def check_request(cls, value)    # validates a mapping's `request`, or ValueError: called when a draft is saved
    def can(cls, request, kind)      # whether it can do full, incremental (request.since) or single (request.single)
    def test(self)                   # one harmless request: words for the person testing
    def pages(self, request, *, since=None, external_id=None)   # yields lists of their records, as dicts
```

An adapter has no method that writes. Everything it sends goes through `providers/http.py` (`Http.send`), which resolves and pins the address, applies the connection's authentication, limits, rate limit and circuit breaker, and reads at most `maxResponseKb`. A new protocol is a class with these four methods, added to `LOS_INTEGRATION_ADAPTERS` ([PROVIDER-ONBOARDING.md §5](PROVIDER-ONBOARDING.md#5-a-protocol-that-isnt-rest-or-soap)).

## 3. Tables

```mermaid
erDiagram
    integration_connections ||--o{ integration_mappings : "has versions of"
    integration_connections ||--o{ configuration_sources : "is the source of"
    integration_connections ||--o{ configuration_records : "sent"
    integration_connections ||--o{ integration_sync_states : ""
    integration_connections ||--o{ integration_sync_runs : ""
    configuration_records ||--o{ configuration_record_versions : "said, over time"
    configuration_records ||--o{ configuration_overrides : ""
    configuration_records ||--o{ configuration_conflicts : ""
    configuration_records ||--o{ integration_sync_items : ""
    integration_mappings ||--o{ configuration_record_versions : "read with"
    integration_mappings ||--o{ integration_sync_runs : "used by"
    integration_sync_runs ||--o{ configuration_record_versions : "filed"
    integration_sync_runs ||--o{ integration_sync_items : "found"
    integration_sync_runs ||--o{ configuration_conflicts : "opened"
    configuration_snapshots ||--o{ application_configurations : "kept by"
    applications ||--o{ application_configurations : "has (Node's table)"
    integration_changes }o--|| integration_governance : "follow the rules of"
```

| Table | What one row is | Kept unchanged by |
|---|---|---|
| `integration_connections` | How one system is reached. `secrets` holds only `enc:v1:` values. `config_version` moves with every change that matters. `key` and `adapter` never change | — |
| `integration_mappings` | One numbered version of a category's mapping: draft, active, replaced or withdrawn. At most one draft and one active for each connection and category | `los_configuration_fixed`: only `status`, `activated_by_name` and `activated_at` ever change |
| `configuration_sources` | Where one category comes from, and its policy. No row, or no connection, is the LOS itself | — |
| `configuration_records` | One product, collateral type or set of rules, as one source has it, and which of ours it is (`internal_key`) | — |
| `configuration_record_versions` | What a record said at one time: values, checksum, effective dates, and the decision on it. At most one pending for each record | `los_configuration_fixed`: once decided, nothing changes. Before that, only the decision columns |
| `configuration_overrides` | A value of ours used in place of theirs, with what theirs was, a reason and an optional expiry | — |
| `configuration_conflicts` | Something a person settles: their value moved under our override, or two records claim one code | — |
| `integration_sync_states` | Where retrieval of one category from one connection stands: cursor, last success, failures | — |
| `integration_sync_runs` | One retrieval. `lease` is the worker's that holds it. At most one open (queued, running, retrying) for each connection and category, and one for each request key | — |
| `integration_sync_items` | What a run found about one record (new, modified, missing, invalid…). Pruned after `history.itemDays` | — |
| `integration_changes` | Something one person proposed and another decides. At most one pending for each kind and subject | `los_configuration_fixed`: once decided, nothing changes |
| `integration_governance` | The one row of rules about changes | — |
| `configuration_snapshots` | A product with every rule that applied, as JSON, kept once for each checksum | `los_configuration_fixed`: never changed |
| `application_configurations` | Which snapshot an application has, numbered. The latest row is in force for it | `los_added_only`: never changed or deleted while the application exists |

Every foreign key is real, including the one to Node's `applications` (written as SQL, as the earlier Django migrations do). Every column with a fixed set of values (statuses, kinds, policies, auth types, environments) has a check constraint, and the uniqueness rules above are partial unique indexes, so they hold whoever writes. The migration reverses cleanly (`tests/test_db_schema.py`).

## 4. How the configuration in force is found

For each product (or collateral type, or the institution) and each category:

1. **No source row, or no connection:** Settings' values apply. This is every category of a new deployment.
2. **A connection:** the record matched to this product is looked up, with its newest approved version whose effective dates contain now, and any active overrides.
3. **A problem** is one of: `suspended`, `missing`, `discontinued`, `not_approved`, `expired`, `stale` (not confirmed for longer than `maxAgeMinutes`), `incomplete`, `currency`, `unavailable`, `not_in_force` or `inconsistent` (for example a minimum above the maximum after both are laid over).
4. **With a problem**, the product is offered with `enabled: false`, which every caller already treats as not offered. Only for `stale` or `expired`, and only if the category's approved policy is `whenUnavailable: use_internal`, Settings' values are used instead and marked `internal_fallback`.
5. **Without one**, the values are laid over the product at the paths `categories.py` gives (for example `eligibility.repaymentShare`).

A product that only the other system has is offered only when a source gives every essential value (`categories.ESSENTIAL`: the rate and its basis, both amount limits, both tenure limits, the facility fee and its type, and the repayment share), so it never borrows the form's default pricing.

## 5. Sequences

### Putting a connection into service

```mermaid
sequenceDiagram
    actor M as Maker
    actor C as Checker
    participant L as LOS
    participant P as Provider
    M->>L: POST /integrations/connections (address, auth type, limits)
    M->>L: PUT /connections/{id}/credentials
    Note over L: encrypted (enc:v1), never shown again
    M->>L: POST /connections/{id}/test
    L->>P: one GET of testPath (address checked and pinned)
    P-->>L: an answer
    L-->>M: ok, tested at config_version n
    M->>L: POST /connections/{id}/activation {active: true}
    L-->>M: a change, pending
    C->>L: POST /changes/{id}/decision {approve}
    Note over L: refused if C edited it, or it changed since it was tested
    L-->>C: active
```

### A synchronisation

```mermaid
sequenceDiagram
    actor S as Staff or schedule
    participant L as LOS (web)
    participant W as Worker
    participant DB as PostgreSQL
    participant P as Provider
    S->>L: POST /integrations/syncs {category, kind, requestKey}
    L->>DB: INSERT run (queued). A second open run for the category, or a reused key, is refused by an index
    L-->>S: the run
    L->>W: synchronise(run) after commit
    W->>DB: claim: queued or due → running, new lease, attempt + 1
    loop each page
        W->>P: GET or SOAP call (pinned, rate limited, retried with backoff)
        P-->>W: a page
        W->>DB: heartbeat, only while the lease is still ours
    end
    W->>DB: one transaction: advisory lock on the category, the run still ours, the mapping and connection unchanged
    Note over W,DB: refuse an empty or shrinking list unless acceptLosses. File new versions, mark missing and discontinued ones, open conflicts
    W->>DB: finish: counts, state, audit
    DB-->>W: commit
    W->>S: notify approvers (after commit)
```

A failure before the transaction writes nothing but the run's status. A retryable one is tried again after 1, 2, 4 and 8 minutes, with up to a fifth more added at random, or later if the provider asks. The fifth failure is final. A worker that stops is noticed by the schedule after 15 minutes without a heartbeat ([INTEGRITY.md](INTEGRITY.md)).

### Switching a category to another system

```mermaid
sequenceDiagram
    actor M as Maker
    actor C as Checker
    participant L as LOS
    participant DB as PostgreSQL
    M->>L: POST /sources/assessment {categories, connectionId, policy}
    L-->>M: checks and impact: products affected, cases to pin
    M->>L: POST /sources/changes
    Note over L: refused while a blocking check fails, or Django doesn't answer every route
    L-->>M: a change, pending
    C->>L: POST /changes/{id}/decision {approve}
    L->>L: route check again (outside the transaction)
    L->>DB: lock: sources, the connection, each category
    L->>DB: every check again
    L->>DB: pin every application not yet pinned to what is in force now
    L->>DB: the source rows: connection, policy, version + 1, what was there before
    DB-->>L: commit
    L-->>C: applied, with the number of cases pinned
```

### Filing an application

```mermaid
sequenceDiagram
    actor A as Applicant
    participant L as LOS
    participant DB as PostgreSQL
    A->>L: POST /applications
    L->>DB: read the configuration in force once (no call to another system)
    L->>L: check amount, tenure, eligibility against it
    L->>DB: transaction: INSERT application, then its snapshot
    Note over L,DB: the snapshot waits for a switch in progress, and is pinned if anything is external
    L-->>A: filed
```

A case is worked from its snapshot when it is pinned (always, once anything is external). With the policy `applications.submitted: follow_until_approval`, a case follows today's configuration until it is approved, and a snapshot is kept then. Moving a pinned case to today's configuration is an **amendment**: proposed by somebody holding the case and approved by another person who may decide cases.
