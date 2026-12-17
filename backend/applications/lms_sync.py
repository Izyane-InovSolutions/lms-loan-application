"""Safe Frappe hand-off: atomic claim, reference guard and no uncertain retries."""
import datetime as dt
import logging
import os

from django.db import transaction

from configuration.blob import read_blob
from core.json import dumps
from core.settings_store import get_setting
from staff.db import execute, fetch_all, fetch_one, now
from staff.inputs import js_slice
from staff.integrations import get_lms_config
from staff.notify import credit_staff_ids, notify_users
from workflow.runtime import system_transition
from .buyouts import lock_case
from .documents import current_documents
from .lms import LmsError, get_lms
from .lms_payload import add_product_extras, build_payload, lusaka_date
from .obligations import checked, lms_hold, lms_split, payments_waiting
from .products import build_collateral_catalog
from .records import add_event, application_row

log = logging.getLogger(__name__)
MAX_AUTOMATIC_ATTEMPTS = 3


def sync_application(application_id, *, actor=None):
    lms = get_lms()
    if not lms:
        execute("UPDATE applications SET lms_sync_status='not_configured' WHERE id=%s", [application_id])
        return "not_configured"
    with transaction.atomic():
        lock_case(application_id)  # so no payment is reversed between this check and the claim
        if lms_hold({"id": application_id}):
            # Never booked before the loans it settles are paid, however it got into the queue. Confirming the last payment queues it again.
            execute("UPDATE applications SET lms_sync_status='waiting',updated_at=%s WHERE id=%s AND lms_sync_status IN ('pending','failed','not_configured')", [now(), application_id])
            return "waiting"
        checked(application_id)
        claimed = application_row(fetch_one("""UPDATE applications SET lms_sync_status='sending',lms_error=NULL,updated_at=%s
            WHERE id=%s AND lms_sync_status IN ('pending','failed','not_configured') RETURNING *""", [now(), application_id]))
    if not claimed:
        return None
    try:
        if claimed["lmsAttempts"] > 0:
            try:
                existing = lms.find_by_reference(claimed["applicantEmail"], claimed["reference"])
            except Exception:
                existing = None
            if existing:
                execute("UPDATE applications SET lms_sync_status='synced',lms_reference=%s,lms_synced_at=%s,lms_error=NULL,updated_at=%s WHERE id=%s", [existing.get("name") or None, now(), now(), application_id])
                add_event(application_id=application_id, actor=actor, type="lms", message=f"Already in the LMS as {existing.get('name') or 'an existing record'}; not sent again")
                return "synced"
        documents = current_documents([application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s", [application_id])])
        urls = {}
        for document in documents:
            if not document["lmsFileUrl"]:
                stored = read_blob(document)
                if not stored:
                    raise LmsError(f'The stored copy of "{document["label"]}" is missing.')
                url = lms.upload_file(data=stored["data"], filename=document["filename"], content_type=document["contentType"])
                execute("UPDATE application_documents SET lms_file_url=%s WHERE id=%s", [url, document["id"]])
                document["lmsFileUrl"] = url
            urls[document["slot"]] = document["lmsFileUrl"]
        payload = add_product_extras(build_payload(claimed, urls), claimed, documents, urls, build_collateral_catalog(get_setting("collateral")), send_security=bool((get_lms_config() or {}).get("sendSecurity")))
        payload.update(lms_split(claimed))
        if lms.config.get("referenceField"):
            payload[lms.config["referenceField"]] = claimed["reference"]
        if get_setting("lms").get("sendPrescreen"):
            screening = application_row(fetch_one("SELECT * FROM prescreens WHERE application_id=%s LIMIT 1", [application_id]))
            if screening:
                payload["ai_prescreening"] = dumps({"outcome": screening["outcome"], "rules": screening["ruleResults"], "review": screening["aiReview"]})
        answer = lms.create_application(payload)
        execute("UPDATE applications SET lms_sync_status='synced',lms_reference=%s,lms_synced_at=%s,lms_attempts=%s,updated_at=%s WHERE id=%s", [answer["reference"], now(), claimed["lmsAttempts"] + 1, now(), application_id])
        add_event(application_id=application_id, actor=actor, type="lms", message=f"Sent to the LMS as {answer['reference']}" if answer["reference"] else "Sent to the LMS")
        return "synced"
    except Exception as error:
        uncertain = isinstance(error, LmsError) and error.uncertain
        status, message = "uncertain" if uncertain else "failed", js_slice(str(error), 500)
        log.warning("[lms] sync %s for %s", status, application_id)
        execute("UPDATE applications SET lms_sync_status=%s,lms_error=%s,lms_attempts=%s,updated_at=%s WHERE id=%s", [status, message, claimed["lmsAttempts"] + 1, now(), application_id])
        notify_users(credit_staff_ids(branch_id=claimed["branchId"]), type="lms_problem", title=f"{claimed['reference']}: " + ("LMS receipt unconfirmed" if uncertain else "LMS hand-off failed"), body="Check the LMS before sending again." if uncertain else message, application_id=application_id, origin=os.environ.get("APP_URL"))
        add_event(application_id=application_id, actor=actor, type="lms", message="The LMS did not confirm receipt. Check the LMS before sending again." if uncertain else f"Sending to the LMS failed: {message}", detail={"status": status})
        return status


def queue_sync(application):
    if not get_lms() or lms_hold(application):
        return False
    execute("UPDATE applications SET lms_sync_status='pending' WHERE id=%s", [application["id"]])
    return True


def retry_due_syncs():
    if not get_lms():
        return {"attempted": 0}
    due = fetch_all("SELECT id FROM applications WHERE lms_sync_status IN ('pending','failed') LIMIT 25")
    attempted = 0
    for row in due:
        current = fetch_one("SELECT lms_sync_status AS status,lms_attempts AS attempts FROM applications WHERE id=%s", [row["id"]])
        if current["status"] == "failed" and current["attempts"] >= MAX_AUTOMATIC_ATTEMPTS:
            continue
        attempted += 1
        sync_application(row["id"])
    return {"attempted": attempted}


def pull_disbursements():
    lms = get_lms()
    if not lms:
        return {"checked": 0, "disbursed": 0}
    candidates = [application_row(row) for row in fetch_all("SELECT * FROM applications WHERE lms_sync_status='synced' AND status IN ('approved','accepted') LIMIT 50")]
    disbursed = 0
    for application in candidates:
        try:
            status = lms.status_of(application["applicantEmail"], application["lmsReference"], application["reference"])
        except Exception:
            status = None
        if not status or not status["disbursed"]:
            continue
        changes = {"terms": {**application["terms"], "paidOutOn": lusaka_date()}} if application.get("terms") else {}
        if "terms" in changes:
            changes["terms"] = dumps(changes["terms"])
        with transaction.atomic():
            lock_case(application["id"])
            waiting = payments_waiting(application)
            if not waiting:
                checked(application["id"])
                moved = system_transition(application, "paid_out", changes=changes, event={"type": "status", "message": f"Paid out, as reported by the LMS ({status['status']})", "visible_to_customer": True})
        if waiting:
            flag_early_payout(application, waiting)
            continue
        if moved:
            disbursed += 1
    return {"checked": len(candidates), "disbursed": disbursed}


def flag_early_payout(application, waiting):
    """The LMS says the loan is paid out, but not everything it pays for is confirmed here. The case stays where it is,
    and the people who pay loans out are told once."""
    if fetch_one("SELECT 1 AS found FROM application_events WHERE application_id=%s AND type='settlement' AND detail->>'problem'='lms_paid_out' LIMIT 1", [application["id"]]):
        return
    add_event(application_id=application["id"], type="settlement", message="The LMS reports this loan as paid out, but these aren’t confirmed here: " + " and ".join(waiting), detail={"problem": "lms_paid_out"})
    notify_users(credit_staff_ids(permission="cases.disburse", branch_id=application["branchId"]), type="settlement_problem", title=f"{application['reference']}: check the payout", body="The LMS reports it as paid out, but these aren’t confirmed: " + " and ".join(waiting) + ".", application_id=application["id"], origin=os.environ.get("APP_URL"))


def release_stale_sends():
    execute("UPDATE applications SET lms_sync_status='uncertain',lms_error='The sync was interrupted. Check the LMS before sending again.' WHERE lms_sync_status='sending' AND updated_at<%s", [now() - dt.timedelta(minutes=15)])
