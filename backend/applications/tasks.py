"""Celery replacements for submission's independent after-response jobs."""
from celery import shared_task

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


@shared_task(name="los.application.zra")
def verify_taxpayer(application_id):
    verify_application(application_id)


@shared_task(name="los.application.submitted")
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


@shared_task(name="los.application.stage_documents")
def send_stage_documents(application_id, origin="", actor=None):
    issue_stage_documents(application_id, origin=origin, actor=actor)


@shared_task(name="los.application.offer_documents")
def generate_offer_documents(application_id):
    from .offer_documents import ensure_offer_documents
    ensure_offer_documents(application_id)


@shared_task(name="los.application.lms")
def send_to_lms(application_id, actor=None):
    sync_application(application_id, actor=actor)


@shared_task(name="los.application.customer_update")
def customer_update(application, notification, origin):
    from accounts.emails import send_application_update_email
    from accounts.sms import text_customer
    send_application_update_email(application["applicantEmail"], reference=application["reference"], headline=notification["headline"], body=notification["body"], url=f"{origin}/my-applications")
    text_customer(application.get("applicantPhone"), f"{notification['headline']} ({application['reference']}). Details: {origin}/my-applications")


@shared_task(name="los.application.action_notifications")
def action_notifications(viewer, action, result, application, origin):
    from staff.notify import follower_ids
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


@shared_task(name="los.application.notify_staff")
def notify_staff(recipients, notification, origin):
    notify_users(recipients, origin=origin, **notification)


@shared_task(name="los.application.rescreen")
def rescreen(application_id):
    run_prescreen(application_id)
