"""One person proposes, another decides.

Every change that could alter what applicants are offered goes through here, whatever it is about: a kind registers
what applying it does, and says in which area the governance policy can let one person do it alone. A change that was
checked when it was proposed is checked again when it is applied, inside the transaction that applies it."""
from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.audit import record_audit
from core.http import fail
from core.rbac import FORBIDDEN, can

from .governance import APPROVE, check_policy, needs_approval, permissions_of, policy, tell
from .models import Change, Governance


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    area: str | None  # None: always a second person, whatever the policy says
    apply: object  # (change, actor) → what to add to the audit entry, or None
    permission: str  # one of ours, or one of core/roles.py


KINDS = {}


def kind(key, label, area, *, permission=APPROVE):
    def register(apply):
        KINDS[key] = Kind(key, label, area, apply, permission)
        return apply
    return register


def may_decide(user, change):
    permission = KINDS[change.kind].permission
    return permission in permissions_of(user) if permission.startswith("integrations.") else can(user, permission)


def present(change, *, full=False):
    found = {"id": change.id, "kind": change.kind, "kindLabel": KINDS[change.kind].label if change.kind in KINDS else change.kind, "subject": change.subject, "title": change.title, "reason": change.reason, "status": change.status,
        "createdBy": change.created_by, "createdByName": change.created_by_name, "createdAt": change.created_at, "decidedByName": change.decided_by_name, "decidedAt": change.decided_at, "decisionNote": change.decision_note}
    return {**found, "before": change.before, "after": change.after, "checks": change.checks} if full else found


def audit(request, actor, change, action, **more):
    record_audit(request=request, actor=actor, action=f"integrations.change_{action}", entity_type="integration_change", entity_id=change.id,
        detail={"kind": change.kind, "subject": change.subject, "title": change.title, "reason": change.reason, "before": change.before, "after": change.after, **more})


def propose(request, actor, key, subject, *, title, reason, payload=None, before=None, after=None, checks=None, authors=()):
    """Files a change, or applies it at once where the policy lets one person. `authors` are the people who wrote
    what is being put into force: none of them can approve it either."""
    entry = KINDS[key]
    alone = entry.area is not None and not needs_approval(entry.area)
    try:
        with transaction.atomic():
            change = Change.objects.create(kind=key, subject=str(subject), title=title, reason=reason, payload=payload or {}, before=before, after=after, checks=checks,
                authors=sorted({str(id) for id in (actor["id"], *authors) if id}), created_by=actor["id"], created_by_name=actor["name"], status="pending", created_at=timezone.now())
            audit(request, actor, change, "proposed")
            if alone:
                settle(request, actor, change, "The policy lets one person do this")
    except IntegrityError as error:
        if "integration_changes_pending_key" in str(error):
            fail(409, "A change to this is already waiting for a decision. Decide or withdraw it first.", "change_pending")
        raise
    if not alone and entry.permission == APPROVE:
        tell(APPROVE, "An integration change needs your decision", f"{actor['name']} proposed: {title}.", but=actor["id"])
    return present(change, full=True)


def settle(request, actor, change, note):
    more = KINDS[change.kind].apply(change, actor) or {}
    change.status, change.decided_by, change.decided_by_name, change.decided_at, change.decision_note = "applied", actor["id"], actor["name"], timezone.now(), note
    change.save(update_fields=["status", "decided_by", "decided_by_name", "decided_at", "decision_note"])
    audit(request, actor, change, "applied", note=note, proposedBy=change.created_by_name, **more)


def decide(request, actor, id, decision, note):
    with transaction.atomic():
        change = Change.objects.select_for_update().filter(id=id).first()
        if not change:
            fail(404, "That change doesn’t exist.", "not_found")
        own = str(change.created_by) == str(actor["id"])
        if not may_decide(actor, change) and not (decision == "withdraw" and own):
            fail(403, FORBIDDEN, "forbidden")
        if change.status != "pending":
            fail(409, "That change isn’t waiting for a decision any more. Refresh the page.", "stale")
        if decision == "withdraw" and not own:
            fail(403, "Only the person who proposed a change can withdraw it. You can reject it.", "forbidden")
        if decision == "approve":
            if str(actor["id"]) in change.authors:
                fail(403, "A different person must approve this: you proposed it, or wrote part of it.", "four_eyes")
            settle(request, actor, change, note)
        else:
            change.status, change.decided_by, change.decided_by_name, change.decided_at, change.decision_note = "withdrawn" if decision == "withdraw" else "rejected", actor["id"], actor["name"], timezone.now(), note
            change.save(update_fields=["status", "decided_by", "decided_by_name", "decided_at", "decision_note"])
            audit(request, actor, change, change.status, note=note, proposedBy=change.created_by_name)
    return present(change, full=True)


# ---------------------------------------------------------------------------
# The rules about all of this, which nobody changes alone
# ---------------------------------------------------------------------------


def propose_governance(request, actor, value, reason):
    before = policy()
    try:
        after = check_policy(value)
    except ValueError as error:
        fail(400, str(error), "invalid_input")
    changed = [section for section in after if after[section] != before[section]]
    if not changed:
        fail(400, "Nothing differs from the rules in force.", "unchanged")
    row = Governance.objects.filter(id=1).first()
    return propose(request, actor, "governance.update", "policy", title=f"Who may change integrations, and how: {', '.join(changed)}", reason=reason, payload={"policy": after, "version": row.version if row else 0},
        before={section: before[section] for section in changed}, after={section: after[section] for section in changed})


@kind("governance.update", "Changing who may change integrations, and how", None)
def change_governance(change, actor):
    row = Governance.objects.select_for_update().filter(id=1).first()
    if (row.version if row else 0) != change.payload["version"]:
        fail(409, "These rules have changed since this was proposed. Reject it and propose it again.", "stale")
    values = {"policy": change.payload["policy"], "version": change.payload["version"] + 1, "updated_by_name": actor["name"], "updated_at": timezone.now()}
    Governance.objects.update_or_create(id=1, defaults=values)
