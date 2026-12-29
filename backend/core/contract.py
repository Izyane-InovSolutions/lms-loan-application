"""Swagger docs straight from the contract (backend/contract/openapi.node.yaml).

The contract is the reviewed description of every Node endpoint (request and response schemas,
error codes, auth scheme). A routed view documents itself with the contract's own operation, so
the Django schema says exactly what the contract says:

    from core.contract import documented

    @documented("POST", "/api/v1/auth/login")
    def login(request): ...

`add_contract_components` (a drf-spectacular postprocessing hook, settings.SPECTACULAR_SETTINGS)
then copies every component those operations reference (`#/components/...`) from the contract
into the generated schema, transitively.

An operation Node never had is documented the same way, from contract/openapi.django.yaml and
contract/openapi.integrations.yaml.
"""

from __future__ import annotations

import copy
import functools
from pathlib import Path

import yaml
from drf_spectacular.utils import extend_schema

CONTRACT_PATH = Path(__file__).resolve().parent.parent / "contract" / "openapi.node.yaml"
ADDITIONS_PATH = CONTRACT_PATH.with_name("openapi.django.yaml")
INTEGRATIONS_PATH = CONTRACT_PATH.with_name("openapi.integrations.yaml")
_REF_PREFIX = "#/components/"


@functools.lru_cache(maxsize=1)
def contract() -> dict:
    with open(CONTRACT_PATH, encoding="utf-8") as handle:
        return yaml.safe_load(handle)


@functools.lru_cache(maxsize=1)
def additions() -> dict:
    """The operations only Django serves, each approved by the owner: those of openapi.django.yaml, and those for
    configuration from other systems in openapi.integrations.yaml. A name or a path in both is an error."""
    with open(ADDITIONS_PATH, encoding="utf-8") as handle:
        found = yaml.safe_load(handle)
    with open(INTEGRATIONS_PATH, encoding="utf-8") as handle:
        more = yaml.safe_load(handle)
    for mine, theirs in ((found["paths"], more["paths"]), (found["components"]["schemas"], more["components"]["schemas"])):
        if repeated := set(mine) & set(theirs):
            raise ValueError(f"openapi.integrations.yaml repeats {sorted(repeated)[0]}, which openapi.django.yaml has.")
        mine.update(theirs)
    found["tags"] += more["tags"]
    return found


def contract_operation(method: str, path: str) -> dict:
    """A deep copy of the contract's operation (path-level parameters folded in)."""
    item = contract()["paths"].get(path)
    if not item or method.lower() not in item:
        item = additions()["paths"].get(path)
    if not item or method.lower() not in item:
        raise KeyError(f"The contract has no {method.upper()} {path}.")
    operation = copy.deepcopy(item[method.lower()])
    if method.upper() == "GET" and path == "/api/v1/admin/templates":
        operation["description"] = operation.get("description", "") + "\n\nDjango fix #16: a newly configured custom document kind includes published version 1 in both published and history on its first overview. Defaults are created when document kinds are saved or during setup (#3); GET never creates defaults."
    if method.upper() == "PUT" and path == "/api/v1/settings/{key}":
        operation["description"] = operation.get("description", "") + "\n\nDjango keep-or-fix #13: branding colour whitespace is trimmed before normalization and saving (owner-approved)."
        operation["description"] += "\n\nDjango fix #15: legacy workflow publications triggered by workflow/offers/stages/lms saves always identify the saving admin in publishedBy. First-read workflow setup runs during migration/startup (#3), never on a GET."
        operation["description"] += "\n\nDjango addition: `key` can be `loanPurposes`, with a LoanPurposePolicy, or part of one, as its value. It is saved as a draft, which changes nothing until somebody else approves it (POST /api/v1/settings/loanPurposes/versions/{version}/decision), and the answer is a LoanPurposeSetting. `enabled` can't be changed here: see POST /api/v1/settings/loanPurposes/activation. It adds 400 `unchanged`."
        operation["description"] += "\n\nDjango addition (owner-approved 18 December 2026): for `products` and `collateral`, 400 `externally_owned` when the value would change a figure another system is the source of (GET /api/v1/integrations/sources), which a save here couldn't put in force. The error also has `category`, `field` and `connection`, the key of that system's connection. Nothing is saved. A value equal to the one in force, and every field another system isn't the source of, still saves; every other key is unaffected. See docs/integrations/API-PRESERVATION.md."
        operation["responses"]["400"]["description"] += "; `externally_owned` (Django, for `products` and `collateral`: the figure comes from another system; with `category`, `field` and `connection`)"
    if method.upper() == "POST" and path == "/api/v1/applications":
        operation["description"] = operation.get("description", "") + "\n\nDjango addition: the body can have a `purpose` (ApplicationPurposeRequest), for a loan that settles others or comes with a clearance letter. Without one, or with NORMAL_LOAN, nothing differs. It adds these errors. 400: `purpose_unavailable`, `loans_required`, `accounts_required`, `too_many_loans`, `too_many_accounts`, `invalid_loan`, `invalid_account`, `invalid_letter`, `invalid_date`, `loan_not_found`, `duplicate_loan`, `duplicate_account`, `quotation_expired`, `settlement_shortfall`, `unsupported_type`. 409: `loan_in_use`. An application with a purpose is answered with that `purpose` as well."
        operation["x-purpose"] = {"$ref": "#/components/schemas/ApplicationPurposeRequest"}
    if path in ("/api/v1/auth/demo", "/api/v1/demo/seed", "/api/v1/demo/clear"):
        operation["description"] = operation.get("description", "") + "\n\nDjango fix #19: always 403 `demo_disabled` in production, whatever LOS_DEMO_ENABLED says. A sample user cannot sign in, or stay signed in, there by any other way either."
    if method.upper() == "GET" and path == "/api/v1/branding":
        from .contract_overrides import branding_version_operation
        branding_version_operation(operation)
    if path.startswith(("/api/otp/", "/api/draft", "/api/ai/")) and method.lower() not in ("get", "head"):
        operation["responses"]["403"] = {
            "description": "`cross_origin`: the request origin differs from this site (keep-or-fix #4).",
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
        }
    shared = item.get("parameters")
    if shared:
        own = {(p.get("name"), p.get("in")) for p in operation.get("parameters", []) if isinstance(p, dict)}
        operation["parameters"] = [copy.deepcopy(p) for p in shared if (p.get("name"), p.get("in")) not in own] + operation.get("parameters", [])
    return operation


def documented(method: str, path: str):
    """`extend_schema` with the contract's operation for METHOD PATH (fails loudly if undocumented)."""
    return extend_schema(operation=contract_operation(method, path))


def _refs(value, found: set) -> None:
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str) and ref.startswith(_REF_PREFIX):
            found.add(ref)
        for entry in value.values():
            _refs(entry, found)
    elif isinstance(value, list):
        for entry in value:
            _refs(entry, found)


def add_contract_components(result, generator=None, request=None, public=None):
    """Postprocessing hook: adds the contract components the schema references but lacks."""
    # drf-spectacular returns each `documented` operation dict as stored on the view, so the
    # overlays below must work on a copy, or every generation would stack them again.
    result["paths"] = copy.deepcopy(result.get("paths", {}))
    source = contract().get("components", {})
    components = result.setdefault("components", {})
    pending: set = set()
    _refs(result.get("paths", {}), pending)
    _refs(components, pending)
    seen: set = set()
    while pending:
        ref = pending.pop()
        if ref in seen:
            continue
        seen.add(ref)
        section, _, name = ref[len(_REF_PREFIX):].partition("/")
        if name in components.get(section, {}):
            continue
        definition = source.get(section, {}).get(name) or additions()["components"].get(section, {}).get(name)
        if definition is None:
            continue
        components.setdefault(section, {})[name] = copy.deepcopy(definition)
        if section == "schemas" and name == "SettingsBranding":
            components[section][name]["description"] = components[section][name].get("description", "") + "\nDjango trims colour whitespace before saving (approved fix #13)."
        _refs(definition, pending)
    for section in list(components):
        components[section] = dict(sorted(components[section].items()))
    from .contract_overrides import apply_parser_errors
    return apply_parser_errors(result, contract())
