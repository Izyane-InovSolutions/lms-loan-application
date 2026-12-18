# Dependencies

What configuration from other systems needs from outside the codebase in Python packages, checked on 18 December 2026. No package was added, upgraded or removed. One package that was already installed is now declared.

## 1. The one change: `lxml` is declared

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

## 3. Known vulnerabilities

`pip-audit` on the clean install found 27 entries for 4 packages, 17 distinct advisories. None is in `lxml`, `zeep` or any package this work uses that the project didn't already use, and **all four packages are pinned as they were at `693c580`**.

| Package | Installed | Pinned by | Advisories | First fixed | Who uses it |
|---|---|---|---|---|---|
| `cryptography` | 45.0.7 | `requirements.txt` `>=44,<46` | 7 | 46.0.5 to 50.0.0 | The whole backend. Connection credentials are encrypted with it (AES-256-GCM, `core/security/secrets.py`, as Settings' credentials always were), and the integrations read client certificates with it |
| `djangorestframework` | 3.16.1 | `requirements.txt` `>=3.16,<3.17` | 5 | 3.17.2 to 3.18.2 | Every endpoint |
| `pytest` | 8.4.2 | `parity/requirements.txt` (tests only) | 1 | 9.0.3 | Tests only, never deployed |
| `werkzeug` | 3.1.1 | Via `openapi-core` (tests only) | 4 | 3.1.4 to 3.1.9 | Tests only, never deployed |

They were not fixed here. The audit says "Avoid unrelated dependency upgrades", each fix crosses a pinned upper bound, and an upgrade of the project's dependencies was being prepared in another session. They are recorded in [ISSUES.md](ISSUES.md) (I-9) for whoever owns that upgrade. `cryptography` and `djangorestframework` should be decided before production, because both are deployed. Whether each advisory applies to how the LOS uses the package was not assessed.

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

The tests also import `openapi_schema_validator` (`tests/integration_case.py`), to check answers against the contract. It isn't declared directly: it arrives with `openapi-core` from `parity/requirements.txt`. Two tests at `693c580` already import it the same way (`tests/test_buyout_reports.py`, `tests/test_credit_report.py`), so this follows the existing pattern rather than starting one. It is recorded as a minor item in [ISSUES.md](ISSUES.md) (I-10).
