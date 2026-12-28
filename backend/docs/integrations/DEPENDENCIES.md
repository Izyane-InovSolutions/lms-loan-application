# Dependencies

What configuration from other systems needs from outside the codebase in Python packages. Checked in the audit on 18 December 2026, when one package that was already installed was declared (§1). Updated in Phase 2 the same day, when four packages with known vulnerabilities moved to fixed versions (§3).

## 1. In the audit: `lxml` is declared

```text
zeep>=4.3.3,<4.4
# Imported directly by integrations/providers/soap_xml.py; zeep also requires lxml>=4.6.0.
lxml>=6.2,<7
```

- **Why.** The SOAP/XML adapter (`integrations/providers/soap_xml.py`) imports `lxml.etree` directly. Before, `lxml` was installed only because `zeep` requires it, so removing or replacing `zeep` would have removed it without warning. The owner approved declaring it (audit §1, item 5).
- **Which version.** The range follows the file's existing style: a lower bound at the version already installed and an upper bound at the next major version. 6.2.1 is what the project's environment and a clean install both have, so nothing moves. It satisfies `zeep`'s own `lxml>=4.6.0`.
- **Nothing else in the file changed** (`git diff requirements.txt` shows these two lines only).

## 2. A clean install

A new, empty virtual environment (Python 3.12), outside the project, with `pip install -r requirements.txt -r requirements-dev.txt`:

| Check | Result |
|---|---|
| Install | Succeeded |
| `pip check` | "No broken requirements found" |
| `lxml`, `zeep` | 6.2.1, 4.3.3: the same as the project's environment |
| `manage.py check` and the integration tests in the project's environment | Pass (see [READINESS.md](READINESS.md)) |

## 3. Known vulnerabilities: fixed in Phase 2

Phase 2 (§3) asked for compatible, targeted updates. Four packages moved to the first release series that fixes every advisory, at its latest patch. Nothing else in either file changed.

| Package | Before | After | Where | Direct or transitive | Deployed |
|---|---|---|---|---|---|
| `cryptography` | 45.0.7 (`>=44,<46`) | 50.0.2 (`>=50.0.2,<51`) | `requirements.txt` | Direct | Yes |
| `djangorestframework` | 3.16.1 (`>=3.16,<3.17`) | 3.18.3 (`>=3.18.3,<3.19`) | `requirements.txt` | Direct | Yes |
| `pytest` | 8.4.2 (`>=8.3,<9`) | 9.0.3 (`>=9.0.3,<9.1`) | `parity/requirements.txt` | Direct | No, tests only |
| `werkzeug` | 3.1.1 | 3.1.9 (`>=3.1.9,<3.2`, a new line) | `parity/requirements.txt` | Transitive, through `openapi-core` | No, tests only |

### 3.1 Before and after

`pip-audit` 2.10.1 on the declared requirements (`pip-audit -r requirements.txt -r requirements-dev.txt`, which resolves them in an environment of its own):

| | Entries | Distinct advisories | Packages |
|---|---|---|---|
| Before (`0388b17`) | 27 | 17 (8 High, 8 Moderate, 1 Low) | 4 |
| After | 0 | 0 | 0: "No known vulnerabilities found" |

Severities are GitHub's, as OSV gives them. The entries outnumber the advisories because two requirement files name the same packages.

### 3.2 Each advisory

"Reachable" says whether this backend can reach the vulnerable code, as far as reading the code shows. It isn't a reason to keep a vulnerable version: every advisory is fixed.

| Advisory | Package | Severity | What it is | Reachable here | Fixed in |
|---|---|---|---|---|---|
| GHSA-2m8g-3cmr-wg3w (CVE-2026-73228) | DRF | Moderate | `request.data` ignores Django's upload size limit for JSON and form bodies | No, as far as found. JSON bodies are read by `core.middleware.JsonBodyMiddleware`, with its own limit. DRF parses only uploads and forms, and no view reads `request.data` | 3.17.2 |
| GHSA-g47c-3xmw-q6m2 (CVE-2026-73229) | DRF | Moderate | `AdminRenderer` can show what a GET would | No: the only renderer is `core.json.NodeJSONRenderer` | 3.17.2 |
| GHSA-33wh-fxxf-88vv (CVE-2026-114138) | DRF | High | A long `Accept` header takes quadratic time | Not on any API route: `core.routing._FixedNegotiation` never reads `Accept`. The OpenAPI document, Swagger and ReDoc views use DRF's own negotiation. They are off unless `LOS_API_DOCS_ENABLED`, and in production only signed-in administrators can reach them | 3.18.2 |
| GHSA-3547-9m27-7rxg (CVE-2026-114136) | DRF | High | `JSONParser` decodes with a codec the client names, which can multiply memory | No: `JSONParser` isn't configured anywhere | 3.18.2 |
| GHSA-xw6w-gcfp-cf8m (CVE-2026-114137) | DRF | High | Deleting through `TokenProxy` deletes nothing | No: `rest_framework.authtoken` isn't installed | 3.18.2 |
| GHSA-r6ph-v2qm-q3c2 (CVE-2026-26007) | cryptography | High | Elliptic-curve public keys aren't checked against the curve's subgroup | No, as far as found. The backend encrypts with AES-GCM and reads PEM certificates. It compares a client key's public half with its certificate's, both entered by an administrator, and verifies no signature and agrees no key with them | 46.0.5 |
| GHSA-m959-cc7f-wv43 (CVE-2026-34073) | cryptography | Low | Name constraints aren't applied to the peer's name in X.509 verification | No: cryptography's X.509 verifier isn't used. TLS is verified by Python's `ssl` module | 46.0.6 |
| GHSA-p423-j2cm-9vmq (CVE-2026-39892) | cryptography | Moderate | A non-contiguous buffer is read past its end | No, as far as found: no such buffer is passed | 46.0.7 |
| GHSA-m2h6-j472-rp4c (CVE-2026-69248) | cryptography | Moderate | A wildcard name escapes a CA's name constraints in the verifier | No: the verifier isn't used | 49.0.0 |
| GHSA-jwv3-5hgf-82ww (CVE-2026-69249) | cryptography | High | Building a chain with repeated certificates takes exponential time | No: the verifier isn't used | 49.0.0 |
| GHSA-g6cj-pr64-35w5 (CVE-2026-69247) | cryptography | High | PKCS#7 decryption is a padding oracle | No: PKCS#7 isn't used | 50.0.0 |
| GHSA-537c-gmf6-5ccf | cryptography | High | The OpenSSL in the published wheels has the issue of OpenSSL's advisory of 9 June 2026 | Assumed so. Every use goes through that OpenSSL, and the OpenSSL advisory wasn't analysed here | 48.0.1 |
| GHSA-6w46-j5rx-g56g (CVE-2025-71176) | pytest | Moderate | On UNIX, `/tmp/pytest-of-{user}` can be taken over by another local user | Only on a shared UNIX machine that runs the tests. Never deployed | 9.0.3 |
| GHSA-hgf8-39gv-g3f2 (CVE-2025-66221) | werkzeug | Moderate | `safe_join` accepts Windows device names, and a read then hangs | No: nothing here serves files with werkzeug. The parity harness uses its `Headers` and `ImmutableMultiDict` only | 3.1.4 |
| GHSA-87hc-h4r5-73f7 (CVE-2026-21860) | werkzeug | Moderate | The same, with an extension or trailing space | No, as above | 3.1.5 |
| GHSA-29vq-49wr-vm6x (CVE-2026-27199) | werkzeug | Moderate | The same, after other path segments | No, as above | 3.1.6 |
| GHSA-g6x2-hccm-hh4m (CVE-2026-102598) | werkzeug | Moderate | The same, with an empty NTFS stream marker | No, as above | 3.1.9 |

No critical or high advisory is left, so none needs an owner or an acceptance.

### 3.3 Whether they work together

| Check | Result |
|---|---|
| A clean install of both files in a new environment, Python 3.12.10 | Succeeded. `pip check`: "No broken requirements found" |
| `drf-spectacular` 0.28.0 with DRF 3.18.3 | Installs (it sets no upper bound), and the OpenAPI document it makes is **byte for byte the same** as with 3.16.1 (1,230,953 bytes) |
| The whole Django suite, in that environment | **1,663 passed, 7 skipped, 0 failed**: the same 7 live ClamAV tests skipped as at `0388b17` |
| The parity suite, in that environment | See [PHASE2.md](PHASE2.md) §5 |

**One package moves back.** `openapi-core` 0.19.5, the newest 0.19, requires `werkzeug<3.1.2`. That cap is what kept `werkzeug` at the vulnerable 3.1.1. With the new floor, pip chooses `openapi-core` 0.19.4, which sets no cap. It is used only by the parity harness (`parity/harness/contract.py`) and one test, and the parity suite is what shows it still validates every answer. The alternative, `openapi-core` 0.20 or later, crosses the file's own upper bound and changes its API. That would be an unrelated upgrade, so it wasn't done.

**What else a clean install resolves today.** The existing ranges also allow newer releases of other packages than the project's own environment has. A fresh install picks those up whether or not this change is made: `boto3` and `botocore` 1.45.3, `pypdf` 7.4.1, `python-dateutil` 4.0.0, `asgiref` 3.14.0, `idna` 3.22, `urllib3` 2.8.1, `PyYAML` 6.0.5 and a few smaller ones. The suite above ran with them. The project's own `.venv` wasn't changed, because other work uses it: install from the requirement files once this is committed.

## 4. Licences

Every runtime package and the licence it declares. None is new to the project except in being declared.

| Package | Licence |
|---|---|
| Django, celery, django-storages, pypdf, httpx | BSD-3-Clause |
| djangorestframework, drf-spectacular, reportlab | BSD |
| **lxml** | **BSD-3-Clause** |
| zeep, redis, django-environ, gunicorn | MIT |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| boto3 | Apache-2.0 |
| psycopg | LGPL-3.0-only (unchanged, used as an installed library) |

## 5. What the integration code imports

From outside the standard library, `integrations/` imports only:

| Package | For |
|---|---|
| `django`, `rest_framework` | Models, endpoints |
| `celery` | The schedule (`tasks.py`) |
| `cryptography` | Reading a client certificate and its expiry (`connections.py`, `health.py`). Credentials are encrypted by the project's existing `core/security/secrets.py`, which uses it too |
| `lxml` | Reading SOAP answers safely (`providers/soap_xml.py`): no network, no DTDs, no entities |

HTTP goes through the standard library and the project's own guarded client (`providers/http.py`), so that every connection can be checked where it is made ([SECURITY.md](SECURITY.md)). `zeep` is used only by the credit bureau's client (`applications/crb_provider.py`), which predates this work and is unchanged.

The tests also import `openapi_schema_validator` (`tests/integration_case.py`), to check answers against the contract. It isn't declared directly: it arrives with `openapi-core` from `parity/requirements.txt`. Two tests at `693c580` already import it the same way (`tests/test_buyout_reports.py`, `tests/test_credit_report.py`), so this follows the existing pattern rather than starting one. It was recorded as a minor item in [ISSUES.md](ISSUES.md) (I-10). *Phase 2: declared in `parity/requirements.txt` (`openapi-schema-validator>=0.6,<0.7`, the range `openapi-core` 0.19 already required), so I-10 is resolved.*
