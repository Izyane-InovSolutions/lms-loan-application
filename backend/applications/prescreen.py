"""Persist deterministic credit policy results and optional advisory AI review."""
import logging

from ai.engine import get_provider, insights_enabled
from ai.review import prescreen_application
from core.json import dumps
from core.settings_store import get_setting
from staff.db import fetch_all, fetch_one, now
from workflow.runtime import case_workflow, system_transition
from .crb_provider import get_crb
from .document_checks import find_form_mismatches
from .documents import current_documents
from .facts import compute_facts, expected_for
from .fact_reasons import fact_reason_details, fact_sources, reason_text
from .geo import address_distance
from .obligations import reviewed_by_hand
from .policy import evaluate_rules
from .records import add_event, application_row, find_application
from .rulesets import flat_rules, get_published_ruleset

log = logging.getLogger(__name__)


def load_fact_inputs(application_id):
    return {"application": find_application(application_id),
            "documents": current_documents([application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s", [application_id])]),
            "points": [application_row(row) for row in fetch_all("SELECT * FROM locations WHERE application_id=%s", [application_id])],
            "crb": application_row(fetch_one("SELECT * FROM crb_reports WHERE application_id=%s ORDER BY created_at DESC LIMIT 1", [application_id]))}


def run_prescreen(application_id, *, actor=None):
    inputs = load_fact_inputs(application_id)
    application, documents, points, crb = (inputs[key] for key in ("application", "documents", "points", "crb"))
    if not application:
        return None
    point = next((point for point in points if point["source"] == "applicant"), points[0] if points else None)
    try:
        distance = address_distance(application, point)
    except Exception:
        distance = {"km": None, "gps": None, "address": {}, "reason": "The distance couldn’t be worked out."}
    facts = compute_facts(application, documents, {"locations": points, "crbScore": crb.get("score") if crb else None, "locationDistanceKm": distance["km"], "addressFound": distance["address"].get("found")})
    ruleset = get_published_ruleset()
    evaluated = evaluate_rules(flat_rules(ruleset), facts, application["loanType"])
    outcome = evaluated["outcome"]
    details = fact_reason_details(application, documents, facts, {"aiOn": bool(get_provider()), "distance": distance, "crbProvider": bool(get_crb())})
    reasons = {fact: reason_text(detail) for fact, detail in details.items()}
    sources = fact_sources(application, facts)
    results = [{**result, **({"reason": reasons[result["fact"]], "reasonDetail": details[result["fact"]]} if reasons.get(result["fact"]) and (result["state"] == "not_evaluated" or result["operator"] == "missing") else {}),
                **({"source": sources[result["fact"]]} if sources.get(result["fact"]) else {})} for result in evaluated["results"]]
    ai_review, ai_error = None, None
    if insights_enabled() and get_provider():
        try:
            ai_review = prescreen_application(loan_type=application["loanType"], applicant=application["data"],
                loan={key: application[key] for key in ("amount", "tenure", "monthlyInstalment", "totalRepayable")},
                documents=[{"id": document["id"], "docType": document["docType"], "slot": document["label"], "required": True, "attached": True, "analysis": document["aiAnalysis"],
                            "formMismatches": find_form_mismatches(document["aiAnalysis"], expected_for(application["loanType"], application["data"], document["slot"])) if document["aiAnalysis"] else []} for document in documents],
                rule_results=[result for result in results if result["state"] != "passed"])
        except Exception as error:
            from staff.inputs import js_slice
            ai_error = js_slice(str(error), 300)
            log.warning("[prescreen] AI review failed for %s", application["reference"])
    stored_facts = {**facts, "_notes": {"reasons": reasons, "sources": sources, "location": {"gps": distance["gps"], "address": distance["address"], "km": distance["km"]}}}
    row = fetch_one("""INSERT INTO prescreens (application_id,ruleset_version,facts,rule_results,outcome,ai_review,ai_error,updated_at)
        VALUES (%s,%s,%s::jsonb,%s::jsonb,%s,%s::jsonb,%s,%s) ON CONFLICT(application_id) DO UPDATE SET
        ruleset_version=excluded.ruleset_version,facts=excluded.facts,rule_results=excluded.rule_results,outcome=excluded.outcome,
        ai_review=excluded.ai_review,ai_error=excluded.ai_error,updated_at=excluded.updated_at RETURNING *""",
        [application_id, ruleset["version"], dumps(stored_facts), dumps(results), outcome, dumps(ai_review), ai_error, now()])
    fired = [result for result in results if result["state"] == "fired"]
    message = f"Credit rules v{ruleset['version']}: " + {"pass": "passed", "refer": "refer to an officer", "decline": "decline recommended"}[outcome]
    if fired:
        message += f" ({len(fired)} {'concern' if len(fired) == 1 else 'concerns'})"
    add_event(application_id=application_id, actor=actor, type="prescreen", message=message, detail={"outcome": outcome, "rulesetVersion": ruleset["version"]})
    if get_setting("prescreen").get("autoDecline") and outcome == "decline" and application["status"] == "submitted":
        current = find_application(application_id)
        if reviewed_by_hand(application_id):
            # Settling loans, or explaining a reported account, is what this case is for: an officer decides it.
            add_event(application_id=application_id, type="prescreen", message="The credit rules recommend a decline. This case is kept for an officer, as its rules say")
            return application_row(row)
        flow = case_workflow(current)["flow"]
        system_transition(current, "declined", expect_state=flow["definition"]["start"], changes={"decided_at": now()}, event={"type": "status", "message": "Declined automatically by the credit rules", "visible_to_customer": True})
    return application_row(row)
