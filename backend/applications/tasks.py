"""Celery replacements for Node's afterResponse jobs (api/_lib/after.js, 13 call sites).

Arguments are ids and explicit non-secret context only (core.task_payload): an acting user
travels as `{id, name}` and is read again here, an application as its id. The inventory of
call sites, retries and idempotency is in docs/coverage/platform.md §4.1.

Acks: Celery's default (acked when started, at most once, as Node's in-process
afterResponse) except for the three idempotent jobs below, which are acked late and requeued
if a worker dies mid-run. None retries automatically; a failure reaches error_reports.
"""
from celery import shared_task

from core.after import BackgroundTask
from core.task_payload import load_actor, recorded_request

from core.security._js import js_truthy
from staff.notify import credit_staff_ids, notify_users
from workflow.definition import resolve_state
from workflow.runtime import case_workflow
from .credit_pull import auto_pull_credit_report
from .eligibility import format_number
from .lms_sync import queue_sync, sync_application
from .preapproval import enter_pre_approval
from .prescreen import run_prescreen
from .records import find_application
from .stage_documents import issue_stage_documents
from .zra_verification import verify_application


@shared_task(base=BackgroundTask, name="los.application.zra", acks_late=True, reject_on_worker_lost=True)
def verify_taxpayer(application_id):
    verify_application(application_id)


@shared_task(base=BackgroundTask, name="los.application.submitted")
def submission_followup(application_id, origin, staff_name=None):
    application = find_application(application_id)
    if not application:
        return
    run_prescreen(application_id)
    auto_pull_credit_report(application)
    enter_pre_approval(application_id, origin=origin)
    who = application.get("companyName") or application["applicantName"]
    notify_users(credit_staff_ids(branch_id=application["branchId"]), type="new_application", title=f"New application {application['reference']}", body=f"{who}, K{format_number(application['amount'])}", application_id=application_id, origin=origin)
    if application.get("assignedRm") and application["assignedRm"] != application.get("sourcedBy"):
        notify_users([application["assignedRm"]], type="team_application", title=f"{staff_name or 'Your agent'} brought in {application['reference']}", body=who, application_id=application_id, origin=origin)
    flow = case_workflow(application)["flow"]
    start = resolve_state(flow["definition"], flow["definition"]["start"], application["loanType"])
    if start.get("handToLms") and queue_sync(application):
        sync_application(application_id)


@shared_task(base=BackgroundTask, name="los.application.stage_documents")
def send_stage_documents(application_id, origin="", actor=None, context=None):
    issue_stage_documents(application_id, origin=origin, actor=load_actor(actor), request=recorded_request(context))


@shared_task(base=BackgroundTask, name="los.application.offer_documents", acks_late=True, reject_on_worker_lost=True)
def generate_offer_documents(application_id):
    from .offer_documents import ensure_offer_documents
    ensure_offer_documents(application_id)


@shared_task(base=BackgroundTask, name="los.application.lms")
def send_to_lms(application_id, actor=None):
    sync_application(application_id, actor=load_actor(actor))


@shared_task(base=BackgroundTask, name="los.application.customer_update")
def customer_update(application_id, notification, origin):
    from accounts.emails import send_application_update_email
    from accounts.sms import text_customer
    application = find_application(application_id)
    if not application:
        return
    send_application_update_email(application["applicantEmail"], reference=application["reference"], headline=notification["headline"], body=notification["body"], url=f"{origin}/my-applications")
    text_customer(application.get("applicantPhone"), f"{notification['headline']} ({application['reference']}). Details: {origin}/my-applications")


@shared_task(base=BackgroundTask, name="los.application.action_notifications")
def action_notifications(actor, action, result, application_id, at_action, origin):
    """`result` is `{recommended, decided, accepted}`; `at_action` the case's `status` and
    `assignedOfficer` as the action left them (later actions may have moved it since)."""
    from staff.notify import follower_ids
    viewer, application = load_actor(actor), find_application(application_id)
    if not viewer or not application:
        return
    application = {**application, **(at_action or {})}
    id, who = application["id"], application.get("companyName") or application["applicantName"]
    if action == "assign" and application.get("assignedOfficer") and application["assignedOfficer"] != viewer["id"]:
        notify_users([application["assignedOfficer"]], type="assigned", title=f"{application['reference']} was assigned to you", body=f"{who}, by {viewer['name']}", application_id=id, origin=origin)
    if result.get("recommended") and application["status"] == "pending_approval":
        notify_users(credit_staff_ids(except_id=viewer["id"], permission="cases.decide", branch_id=application.get("branchId")), type="awaiting_decision", title=f"{application['reference']} is waiting for a decision", body=f"{viewer['name']} recommended it. {who}", application_id=id, origin=origin)
    followers = [id for id in follower_ids(application) if id != viewer["id"]]
    if result.get("decided"):
        notify_users(followers, type="decided", title=f"{application['reference']} was {result['decided']}", body=who, application_id=id, origin=origin)
    if result.get("accepted"):
        notify_users(followers, type="offer_accepted", title=f"{application['reference']}: offer accepted", body=f"{who}. Ready for payout.", application_id=id, origin=origin)


@shared_task(base=BackgroundTask, name="los.application.notify_staff")
def notify_staff(recipients, notification, origin):
    notify_users(recipients, origin=origin, **notification)


@shared_task(base=BackgroundTask, name="los.application.rescreen", acks_late=True, reject_on_worker_lost=True)
def rescreen(application_id):
    run_prescreen(application_id)
