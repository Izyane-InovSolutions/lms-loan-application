"""Staff notifications (api/_lib/notify.js): the bell rows, the emails, who gets them, the
daily overdue digest and the unread count."""

from __future__ import annotations

import datetime as dt
import logging

from core.roles import roles_with
from core.settings_store import get_setting

from .db import execute, fetch_all, fetch_one, now

log = logging.getLogger("los.notify")

# src/domain/applications.js OPEN_STATUSES.
OPEN_STATUSES = ["submitted", "in_review", "info_requested", "pending_approval"]


def sees_branch(person: dict, branch_id) -> bool:
    """api/_lib/branches.js seesBranch: any case with no branch, else their branch, or none of their own."""
    return not branch_id or not person.get("branch_id") or person.get("branch_id") == branch_id or person.get("role") == "admin"


def notify_users(user_ids, *, type: str, title: str, body=None, application_id=None, origin: str | None = None) -> None:  # noqa: A002
    """A bell row for each active person (who can see the case's branch), and an email unless
    staff emails are off or they opted out. Never raises."""
    ids = list(dict.fromkeys(user_id for user_id in user_ids if user_id))
    if not ids:
        return
    try:
        active = fetch_all("SELECT * FROM users WHERE id = ANY(%s::uuid[]) AND status = 'active'", [ids])
        application = (
            fetch_one("SELECT branch_id FROM applications WHERE id = %s LIMIT 1", [application_id]) if application_id else None
        )
        people = [person for person in active if sees_branch(person, application["branch_id"])] if application else active
        if not people:
            return
        rows = []
        for person in people:
            rows.append(
                fetch_one(
                    "INSERT INTO notifications (user_id, type, title, body, application_id) VALUES (%s, %s, %s, %s, %s) RETURNING id, user_id",
                    [person["id"], type, title, body, application_id],
                )
            )
        staff_email = (get_setting("notifications") or {}).get("staffEmail")
        if not staff_email or not origin:
            return
        from core.email import send_staff_notification_email

        link = f"{origin}/admin/applications/{application_id}" if application_id else f"{origin}/admin"
        for person in people:
            prefs = person.get("notification_prefs") or {}
            if person.get("is_demo") or (isinstance(prefs, dict) and prefs.get("email") is False):
                continue
            try:
                send_staff_notification_email(person["email"], name=person["name"], title=title, body=body, url=link)
                row = next(entry for entry in rows if entry["user_id"] == person["id"])
                execute("UPDATE notifications SET emailed_at = %s WHERE id = %s", [now(), row["id"]])
            except Exception as error:  # noqa: BLE001
                log.warning("[notify] email to staff failed: %s", error)
    except Exception as error:  # noqa: BLE001
        log.warning("[notify] %s not recorded: %s", type, error)


def credit_staff_ids(*, except_id=None, permission: str = "cases.work", branch_id=None) -> list:
    """Active staff whose role holds `permission`, optionally leaving someone out, and with a
    branch only those who see that branch's cases."""
    role_keys = roles_with(permission)
    if not role_keys:
        return []
    sql = "SELECT id FROM users WHERE role = ANY(%s) AND status = 'active'"
    params: list = [role_keys]
    if except_id:
        sql += " AND id <> %s"
        params.append(except_id)
    if branch_id:
        sql += " AND (branch_id IS NULL OR branch_id = %s OR role = 'admin')"
        params.append(branch_id)
    return [row["id"] for row in fetch_all(sql, params)]


def follower_ids(application: dict) -> list:
    """Who follows a case besides credit staff: who brought it in, their RM and the officer."""
    return [value for snake, camel in (("sourced_by", "sourcedBy"), ("assigned_rm", "assignedRm"), ("assigned_officer", "assignedOfficer")) if (value := application.get(camel, application.get(snake)))]


def send_overdue_digest(*, origin: str | None = None, notify: bool = True) -> int:
    """Cron: one nudge per officer (or the credit staff of the branch) about cases open longer
    than the target (Settings → Workflow). Returns how many cases are overdue."""
    sla_days = (get_setting("workflow") or {}).get("slaDays")
    cutoff = now() - dt.timedelta(milliseconds=float(sla_days if sla_days is not None else 0) * 86400000)
    overdue = fetch_all(
        """
        SELECT assigned_officer AS officer, branch_id, count(*)::int AS count FROM applications
        WHERE status = ANY(%s) AND submitted_at < %s
        GROUP BY assigned_officer, branch_id
        """,
        [OPEN_STATUSES, cutoff],
    )
    from core.json import js_number

    days = js_number(sla_days) if isinstance(sla_days, (int, float)) and not isinstance(sla_days, bool) else str(sla_days)
    for row in overdue if notify else []:
        count = row["count"]
        title = f"{count} {'case has' if count == 1 else 'cases have'} been open more than {days} days"
        recipients = [row["officer"]] if row["officer"] else credit_staff_ids(branch_id=row["branch_id"])
        notify_users(recipients, type="overdue", title=title, body="Assigned to you." if row["officer"] else "Nobody has taken them yet.", origin=origin)
    return sum(row["count"] for row in overdue)


def unread_count(user_id) -> int:
    return fetch_one("SELECT count(*)::int AS count FROM notifications WHERE user_id = %s AND read_at IS NULL", [user_id])["count"]
