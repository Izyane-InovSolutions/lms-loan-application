"""What the bureau's answer to a Product 109 request was. The report's figures are credit_report.py's.

"109" is the product asked for. The bureau's response code is something else, and can be 109 too. Its
schema lists no codes and has no message to go with one, so a code means only what the bureau has told us.
A request that fails (refused sign-in, fault, time-out, unreadable answer) is a CrbError and is never stored."""
from .products import obj

# The response codes the bureau has confirmed to mean that it has no record of the person: none yet. It
# answered 109, without a report, about its own test person on 15 December 2026, and hasn't said what that means.
NO_RECORD_CODES = ()


def outcome_of(report):
    """One word for a stored report. It is worked out when read, so a code the bureau explains later also
    explains the answers already stored. The words are documented in contract/openapi.django.yaml."""
    if report.get("found") is False:
        code = report.get("responseCode")
        return "no_record" if code in NO_RECORD_CODES else "empty" if code is None else "unconfirmed"
    identity = obj(report.get("identity"))
    if identity.get("mismatch"):
        return "identity_mismatch"
    return "report" if report.get("sample") or identity.get("reportedNrc") else "incomplete"


def found_of(outcome):
    """True for a report (outcome_of says if it is about someone else), False where the bureau has no record
    of the person, and None where it sent no report and its answer doesn't say why."""
    return None if outcome in ("empty", "unconfirmed") else outcome != "no_record"
