"""Workflow steps of the daily maintenance run (staff/maintenance.py STEP_IMPLEMENTATIONS)."""
import logging

from staff.db import fetch_all, now
from applications.records import application_row
from .runtime import system_transition

log = logging.getLogger("los.cron")


def expire_offers(origin):
    """api/_handlers/workflow.js expireOffers: offers not accepted in time lapse, and the
    customer is told. Only offers get a deadline (on entering the offer state), so every
    approved case past it is one. Each move is optimistic (state and version as read), so a
    rerun after an interruption, or two overlapping runs, lapse an offer once and email once."""
    from accounts.emails import send_application_update_email

    due = [application_row(row) for row in fetch_all("SELECT * FROM applications WHERE status = 'approved' AND offer_expires_at < %s", [now()])]
    lapsed = []
    for candidate in due:
        moved = system_transition(candidate, "expired", expect_state=candidate["state"], changes={"closed_reason": "Offer not accepted in time"},
            event={"type": "status", "message": "The offer expired before it was accepted", "visible_to_customer": True})
        if moved:
            lapsed.append(moved["application"])
    for application in lapsed:
        try:
            send_application_update_email(application["applicantEmail"], reference=application["reference"], headline="Your loan offer has expired",
                body="The loan offer on your application was not accepted in time, so it has lapsed. You are welcome to apply again.", url=f"{origin}/my-applications")
        except Exception as error:  # noqa: BLE001 - .catch(() => {})
            log.warning("[cron] offer expiry email to %s not sent: %s", application["reference"], error)
    return len(lapsed)
