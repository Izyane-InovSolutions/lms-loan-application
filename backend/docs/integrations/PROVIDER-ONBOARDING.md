# Connecting a particular system

How to connect a specific LMS or core banking system, such as Oracle FLEXCUBE. The LOS has no mapping for any real system: none was built, because no approved specification or test environment was available. Don't take a field name, path or code from anywhere but that system's own approved documentation and test environment. A mapping that looks right without them is a guess.

## 1. What to get from the system's owner first

Nothing here is specific to FLEXCUBE or any other product, and nothing has been received for any system yet. Tick each item off for each system, and keep what was received with the connection's records.

| # | Ask for | Including | Used for | Received |
|---|---|---|---|---|
| 1 | **The approved specification** | OpenAPI or WSDL with its schemas, in the version that will be in production | The mapping's paths, operations and fields come from it, and nothing else | Not yet |
| 2 | **Authentication** | Which of basic, bearer token, API key (and its header), OAuth 2.0 client credentials (token address, scope); whether a client certificate is required; how credentials are issued, how long they last and how they are rotated | The connection's `authType`, credentials and certificates ([ADMIN-GUIDE.md](ADMIN-GUIDE.md)) | Not yet |
| 3 | **A test environment** | An address that answers like production, test credentials, and test data that covers every product type, including a withdrawn product | Every step of §6 is tried there first | Not yet |
| 4 | **Network access** | The addresses and ports the LOS must reach; whether they are on a private network (then the host names for `LOS_INTEGRATION_PRIVATE_HOSTS`); the authority that signs their TLS certificate; their allow-listing of the LOS's addresses | The firewall, `LOS_INTEGRATION_PRIVATE_HOSTS` and `caCertificate` ([SECURITY.md §4](SECURITY.md#4-what-the-deployment-must-provide)) | Not yet |
| 5 | **Endpoints or operations** | For each category: the path or SOAP operation that lists it, the one that reads one record, and their written confirmation that each only reads | `request.path`, `operation` and `single` in the mapping | Not yet |
| 6 | **The product catalogue's format** | Identifiers and codes that don't change; names; rates and their basis (yearly or monthly, percent or fraction, flat or reducing); amounts and their currency and unit (ngwee or kwacha); tenures and their unit; fees and how they are charged; eligibility and debt service figures; effective and end dates; which fields may be empty | Choosing each transform. A rate read in the wrong unit is the most likely costly mistake | Not yet |
| 7 | **The collateral catalogue's format** | Collateral types and their codes, haircuts, loan-to-value ratios, and valuation rules if any | The `collateral_types`, `haircuts`, `ltv_ratios` and `collateral_valuation_rules` mappings. A type must be matched to one that exists in Settings ([DECISIONS.md D-8](DECISIONS.md#d-8-a-product-only-the-other-system-has)) | Not yet |
| 8 | **Terms and conditions' format** | Text or a document reference, their version, and when a new version applies | The recorded `terms_and_conditions` category | Not yet |
| 9 | **Every code list** | Statuses, segments, frequencies, calculation methods, currencies, collateral types | `values` lists every word that can come, and a word not listed makes a record invalid | Not yet |
| 10 | **The error format** | What an error looks like, which errors are temporary, what a refused credential and a maintenance window look like | What a failure means, and whether to try again | Not yet |
| 11 | **Rate limits** | Requests per minute or day, and how a limit is signalled (`429`, `Retry-After`) | `limits.requestsPerMinute`, `syncEveryMinutes` | Not yet |
| 12 | **Pagination** | Page or offset, the largest page, and whether the answer gives a total | `pagination`, including `total` so that a short list is caught | Not yet |
| 13 | **Incremental retrieval** | Whether changes since a time can be asked for, with which parameter and format, and whether withdrawals are included | `since` for incremental runs; `fullEveryHours` otherwise | Not yet |
| 14 | **Retirement** | How a product that is withdrawn is shown: a status, an end date, or removal from the list | `record.status` with `discontinued`, `effectiveTo`, or `missingAfter` | Not yet |
| 15 | **Their security requirements** | Anything they require of the LOS: IP allow-listing, mutual TLS, request signing, audit, data handling, a security review | The connection and the deployment, before production | Not yet |
| 16 | **Who confirms the data, and who signs off** | Named people on their side | §6 | Not yet |

## 2. Map their model to our categories

The 24 categories and their fields are in `GET /integrations/catalogue` (and `integrations/categories.py`). For each one the system can supply, write down:

| Our field | Their path | Their unit or code | Transform | Notes |
|---|---|---|---|---|
| `interestRate` with `interestBasis` | for example `pricing.rate` | for example a yearly percent | `annual_percent_to_monthly_fraction` with the basis `month` | The rate is a fraction, charged each month (`month`) or once on the whole loan (`loan`). Confirm with them how theirs is quoted |
| `minAmount`, `maxAmount` | | kwacha or ngwee | `number` or `minor_units` | |
| `minTenure`, `maxTenure` | | months, years or days | none, `years_to_months`, `days_to_months` | Days must be whole months of 30 |
| `facilityFee` with `facilityFeeType` | | percent or amount | `percent_to_fraction`, or a constant type | |
| `repaymentShare` | | percent | `percent_to_fraction` | |
| `frequencies`, `calculations` | | their codes | `list` with `values` | Only these will be accepted for the product's terms |
| `currency` | | | `upper` | A product in another currency than `LOS_CURRENCY` is never offered |

- **Which product is which.** Each of their products is matched once to one of ours, or to a new product that only they have. Every other category of the same connection with the same code follows that match. Decide this table with the credit department before the first run.
- **Rules.** Buyout and consolidation rules from the system become a draft of the LOS's loan policy, approved like any other. Penalties, grace periods, insurance, repayment methods, terms and conditions, valuation rules and restructuring are recorded and shown, not calculated with ([DECISIONS.md D-9](DECISIONS.md#d-9-what-each-category-does)).
- **What can't be mapped is left internal.** A category doesn't have to come from one system. A hybrid configuration is normal.

## 3. REST/JSON

The `rest_json` adapter sends `GET`, or `POST` only to a path whose last part says it reads (it starts with one of `get`, `query`, `list`, `read`, `find`, `search`, `retrieve`, `fetch`, `inquire`, `enquire`, `lookup`, `view`, `select`, `export`, `browse`, and has no word such as `create`, `update`, `pay`, `close` or `approve`: `providers/base.py` `READS` and `WRITES`). It reads JSON without NaN or Infinity, from the records path you give, page by page. [ADMIN-GUIDE.md §3](ADMIN-GUIDE.md#3-a-mapping-for-each-category) has the format.

## 4. SOAP

The `soap_xml` adapter builds an envelope (SOAP 1.1 or 1.2) from checked names and values, and reads the answer without a DTD, entities or anything fetched from elsewhere. Element names lose their prefix, attributes are `@name`, and an element that appears twice is a list.

```json
{"request": {"path": "/services/ProductService", "operation": "QueryProducts", "namespace": "urn:their:products:v1", "action": "urn:their:products:v1/QueryProducts",
             "version": "1.1", "parameters": {"Channel": "LOS"}, "records": "QueryProductsResponse.Products.Product",
             "pagination": {"style": "page", "parameter": "PageNo", "sizeParameter": "PageSize", "size": 100, "total": "QueryProductsResponse.Total"},
             "single": {"operation": "GetProduct", "parameter": "ProductCode", "records": "GetProductResponse.Product"}},
 "record": {"id": "Code", "label": "Description", "status": "Status", "discontinued": ["C"], "effectiveFrom": "StartDate", "dateFormat": "%d-%b-%Y"},
 "fields": [{"target": "interestRate", "source": "Rate.Value", "transform": "annual_percent_to_monthly_fraction"}]}
```

These names are an illustration of the format, not of any real system. Only an operation whose name reads is called, by the same rule (`GetProducts`, `QueryProduct`, but never `GetAndCloseProduct`). A SOAP fault fails the run without its text being kept, because a fault can repeat the request.

**For FLEXCUBE in particular:** which services it offers depends on its version and on how the bank has deployed it, and no specification of either was available. Use only the version and services the bank's FLEXCUBE team confirms, with their WSDL, and confirm with them that each operation only reads. An operation that creates, modifies, authorises or closes anything must never appear in a mapping.

## 5. A protocol that isn't REST or SOAP

Write an adapter with the four methods of `integrations/providers/base.py` `Adapter`. It must have no method that writes. It must send everything through `Http.send`, which applies the address checks, authentication, limits and circuit breaker. Its `check_request` must refuse anything that could change something in the other system. Add its class to `LOS_INTEGRATION_EXTRA_ADAPTERS` ([OPERATIONS.md](OPERATIONS.md#settings)). Give it tests against a stand-in server like those in `tests/test_integrations_resilience.py`, and have it reviewed before it is used.

## 6. Verifying before production

1. **In their test environment:**
   1. Create the connection (`environment: uat`), test it, and put it into service.
   2. Draft each mapping.
   3. Preview it against a sample from their documentation, then against their live answer.
   4. Publish it, then run a full retrieval.
2. **Compare every record with their own screens**, field by field, with somebody from their side: rates, limits, fees and tenures. Record who compared what and when.
3. **Try what goes wrong:** a withdrawn product, a changed rate, a product that comes back, their system unavailable, an expired credential. Check that the LOS does what [ADMIN-GUIDE.md](ADMIN-GUIDE.md) says.
4. **Assess the switch** (`POST /integrations/sources/assessment`) and read the impact with the credit department: which products change, which stop, and how many cases are pinned.
5. **Have it signed off**, by their owner and by the institution, before a production connection is created. A production LOS switches only to a production connection.
6. **Only then:**
   1. Create the production connection and enter its credentials.
   2. Test it.
   3. Retrieve and compare again.
   4. Switch the categories, one group at a time.

Tests against the stand-in system (`tests/integration_case.py`) prove the LOS's side. They prove nothing about a real system, and passing them doesn't make a connection production-verified.
