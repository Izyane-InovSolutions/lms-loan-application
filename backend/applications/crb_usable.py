"""Whether a case's latest credit report can support a pre-approved offer (api/_lib/crb/usable.js).

A stored report is not enough: the bureau's answer may hold no credit profile, or be about someone else. What is in
the report decides, never its responseCode, whose meaning the bureau hasn't confirmed (crb_outcome.py).
Only the newest report counts, so an unusable one is never passed over for an older good one.
Node has the same rule and the same words: change both together."""
import os

from django.conf import settings

from core.http import HttpError
from core.security._js import js_truthy
from staff.db import fetch_one
from .crb_normalize import safe_str
from .crb_provider import identity_for
from .products import obj

REFUSALS = {
    "applicant_unverified": "The credit bureau can’t be asked about this applicant, because the application has no usable NRC and name: send it to full review.",
    "no_report": "The credit report isn’t in yet: run the credit check first, or send it to full review.",
    "sample": "The latest credit report is test data, not the applicant’s: run the credit check again, or send it to full review.",
    "no_profile": "The credit bureau’s latest answer has no credit profile, and doesn’t say why: run the credit check again, or send it to full review.",
    "identity_mismatch": "The latest credit report is for a different NRC from the applicant’s: send it to full review.",
    "incomplete": "The latest credit report is incomplete: run the credit check again, or send it to full review.",
}


class UnusableCreditReport(HttpError):
    """The 409 for an offer without a usable report. `check` is for the audit, written once the action is rolled back."""
    def __init__(self, check):
        super().__init__(409, check["message"], "invalid_state")
        self.check = check


def is_production():
    """The same test as the bureau test identity's (crb_provider.py)."""
    return settings.IS_PRODUCTION or os.environ.get("VERCEL_ENV") == "production"


def has_content(value):
    """Whether the bureau sent any value here. A zero counts: someone with no debts still has a profile."""
    if isinstance(value, (dict, list)):
        return any(has_content(entry) for entry in (value.values() if isinstance(value, dict) else value))
    return not isinstance(value, bool) and safe_str(value) is not None


def applicant_nrc(application):
    try:
        return identity_for(application)["nrc"]
    except HttpError:
        return None


def report_refusal(application, row):
    """Why `row`, the case's newest crb_reports row, can't support the offer: a REFUSALS key, or None when it can."""
    nrc = applicant_nrc(application)
    if not nrc:
        return "applicant_unverified"
    if not row:
        return "no_report"
    report = obj(row["report"])
    sample = js_truthy(report.get("sample")) or row["provider"] == "demo"
    if (sample or js_truthy(report.get("testIdentity"))) and is_production():
        return "sample"
    # The sample bureau makes its report from the applicant's own NRC, and returns no profile to check.
    if sample:
        return None
    if report.get("found") is not True:
        return "no_profile"
    identity, data = obj(report.get("identity")), obj(report.get("reportData"))
    reported = identity.get("reportedNrc")
    if js_truthy(identity.get("mismatch")) or reported and reported != nrc:
        return "identity_mismatch"
    content = has_content([data.get("scoreOutput"), data.get("accountList"), data.get("summary")])
    return None if reported and identity.get("reportedName") and content else "incomplete"


def credit_report_check(application):
    """The case's newest report: reportId, refusal and message, the last two None when it can support the offer."""
    row = fetch_one("SELECT id, provider, report FROM crb_reports WHERE application_id=%s ORDER BY created_at DESC LIMIT 1", [application["id"]])
    refusal = report_refusal(application, row)
    return {"reportId": str(row["id"]) if row else None, "refusal": refusal, "message": REFUSALS.get(refusal)}


def require_usable_report(application):
    check = credit_report_check(application)
    if check["refusal"]:
        raise UnusableCreditReport(check)
    return check
