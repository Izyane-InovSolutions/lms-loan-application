"""Consent-guarded, serialized bureau enquiries and their audit trail."""

from django.db import transaction

from core.audit import record_audit
from core.http import report_error
from core.json import dumps
from core.kv import kv
from core.settings_store import get_setting
from staff.db import execute, fetch_one
from .applicant_rules import CRB_NOT_APPLICABLE, crb_applies
from .crb_provider import CrbError, get_crb, identity_for
from .obligation_notices import note_bureau_accounts
from .prescreen import run_prescreen
from .records import add_event


class CreditPullError(Exception):
    def __init__(self, status, message, code):
        super().__init__(message)
        self.status, self.code = status, code


def event_message(provider, score, report, unchanged):
    if provider.sample:
        return f"Credit bureau score {score} (sample data)"
    if report.get("found") is False:
        headline = "Credit bureau: no report for this NRC" + (f" (response code {report['responseCode']})" if report.get("responseCode") is not None else "")
    else:
        headline = f"Credit bureau score {score if score is not None else 'not given'}" + (f", grade {report['grade']}" if report.get("grade") else "")
    notes = []
    if report.get("testIdentity"):
        notes.append(f"bureau test identity {report['testIdentity']['nrc']}, not the applicant")
    if unchanged:
        notes.append("unchanged since the previous report")
    if (report.get("identity") or {}).get("mismatch"):
        notes.append("the bureau returned a different NRC — check before relying on it")
    return "; ".join([headline, *notes])


def pull_credit_report(application, *, actor=None, request=None):
    provider = get_crb()
    if not provider:
        raise CreditPullError(400, "No credit bureau is connected.", "crb_not_configured")
    if not crb_applies(application["loanType"], application["data"]):
        raise CreditPullError(422, CRB_NOT_APPLICABLE, "crb_not_applicable")
    consent = fetch_one("SELECT id FROM consents WHERE application_id=%s AND type IN ('crb','crb_notice') AND granted=true LIMIT 1", [application["id"]])
    if not consent:
        raise CreditPullError(403, "The applicant has not consented to a credit bureau check.", "no_consent")
    try:
        identity = identity_for(application)
    except Exception as error:
        raise CreditPullError(getattr(error, "status", 400), str(error), getattr(error, "code", "crb_identity")) from error
    key = f"los:crb-pull:{application['id']}"
    if kv.set(key, (actor or {}).get("id") or "system", nx=True, ex=180) is None:
        raise CreditPullError(409, "A credit report is already being pulled for this application. Try again in a moment.", "crb_in_progress")
    try:
        pulled = provider.fetch_report(identity)
    except CrbError as error:
        message = str(error) + (" It may still have recorded the enquiry." if error.uncertain else "")
        add_event(application_id=application["id"], actor=actor, type="crb", message=f"{'Credit' if actor else 'Automatic credit'} bureau check failed: {message}")
        record_audit(request=request, actor=actor, action="application.crb_failed", entity_type="application", entity_id=application["id"], detail={"provider": provider.name, "code": error.code, "uncertain": error.uncertain, "automatic": not actor})
        report_error(source="crb", message=f"{error.code}: {error}", route="POST /applications/:id/crb" if actor else "automatic pull", detail={"provider": provider.name})
        raise CreditPullError(503 if error.code in ("crb_not_configured", "crb_contract_mismatch", "crb_insecure_url") else 502, message, error.code) from error
    finally:
        kv.delete(key)
    score, report = pulled["score"], pulled["report"]
    previous = fetch_one("SELECT report FROM crb_reports WHERE application_id=%s ORDER BY created_at DESC LIMIT 1", [application["id"]])
    unchanged = bool(report.get("fingerprint")) and (previous or {}).get("report", {}).get("fingerprint") == report["fingerprint"]
    with transaction.atomic():
        execute("INSERT INTO crb_reports(application_id,provider,score,report,requested_by) VALUES (%s,%s,%s,%s::jsonb,%s)", [application["id"], provider.name, score, dumps(report), (actor or {}).get("id")])
        add_event(application_id=application["id"], actor=actor, type="crb", message=("" if actor else "Pre-screening: ") + event_message(provider, score, report, unchanged))
    record_audit(request=request, actor=actor, action="application.crb_checked", entity_type="application", entity_id=application["id"], detail={"provider": provider.name, "automatic": not actor,
        **({"bureauRequest": report["requestNo"]} if report.get("requestNo") else {}), **({"identityMismatch": True} if (report.get("identity") or {}).get("mismatch") else {})})
    note_bureau_accounts(application, request)
    run_prescreen(application["id"], actor=actor)
    return pulled


def auto_pull_credit_report(application):
    if get_setting("crb").get("autoPull") is False or not get_crb():
        return None
    if not crb_applies(application["loanType"], application["data"]):
        add_event(application_id=application["id"], type="crb", message=f"No credit bureau check: {CRB_NOT_APPLICABLE}")
        return None
    try:
        return pull_credit_report(application)
    except CreditPullError as error:
        if error.code in ("no_consent", "crb_in_progress"):
            return None
        if not error.code.startswith("crb_") or error.code == "crb_identity":
            add_event(application_id=application["id"], type="crb", message=f"Automatic credit bureau check skipped: {error}")
        return None
