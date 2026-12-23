"""What the bureau's answer to a Product109 request was. The report's figures are credit_report.py's.

Product109, the credit profile, is the product asked for. The answer has a field named responseCode, and the
bureau hasn't confirmed what it means: it may simply repeat the product number. The one live answer so far, about
the bureau's own test person, had 109 there and no credit profile. Neither the field nor a missing profile shows
that the person has no credit record.
A request that fails (refused sign-in, fault, time-out, unreadable answer) is a CrbError and is never stored."""
from .products import obj

# The responseCode values the bureau has confirmed to mean that it has no record of the person: none. 109 doesn't
# belong here. It is the product's number, and if the field only repeats it, every answer without a profile would
# be called "no record".
NO_RECORD_CODES = ()


def outcome_of(report):
    """One word for a stored report. It is worked out when read, so a change here also applies to the answers
    already stored. The words are documented in contract/openapi.django.yaml."""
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
