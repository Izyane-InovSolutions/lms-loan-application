"""Workflow graph rules shared with src/domain/workflow.js."""
import re
import unicodedata

from core.roles import PERMISSIONS
from core.security._js import js_string, js_trim, js_truthy
from staff.inputs import text
from staff.roles import js_length, missing_for_state

FINALS = {"paid_out": {"outcome": "disbursed", "label": "Paid out"}, "declined": {"outcome": "declined", "label": "Declined"}, "withdrawn": {"outcome": "withdrawn", "label": "Withdrawn"}, "expired": {"outcome": "expired", "label": "Offer expired"}}
KINDS = {
    "move": {"label": "Move on", "tone": "forward", "permission": "cases.work", "forward": True},
    "return": {"label": "Send back", "tone": "neutral", "permission": "cases.work", "forward": False},
    "recommend": {"label": "Recommend", "tone": "forward", "permission": "cases.recommend", "forward": True},
    "approve": {"label": "Approve", "tone": "forward", "permission": "cases.decide", "forward": True},
    "reject": {"label": "Reject", "tone": "danger", "permission": "cases.decide", "forward": True, "to": "declined"},
    "pay_out": {"label": "Mark as paid out", "tone": "forward", "permission": "cases.disburse", "forward": True, "to": "paid_out"},
}
PHASES = {"review": "Before the decision", "decided": "After approval", "accepted": "After the customer accepts"}
PRODUCTS = ("personal", "business")
TEMPLATE_LABELS = {"offer_letter": "Offer letter", "loan_agreement": "Facility letter"}
PROTOTYPE_KEYS = {"constructor", "__proto__", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString", "valueOf", "toString", "__defineGetter__", "__defineSetter__", "__lookupGetter__", "__lookupSetter__"}


def known_key(value, mapping):
    # Node uses property lookup here rather than Object.hasOwn; preserve inherited keys.
    return isinstance(value, str) and (value in mapping or value in PROTOTYPE_KEYS)


def obj(value):
    return value if isinstance(value, dict) else {}


def array(value):
    return value if isinstance(value, list) else []


def unique(values):
    return list(dict.fromkeys(values))


def state_by_id(definition, id):
    return next((state for state in definition.get("states", []) if state.get("id") == id), None)


def applies_to(state, subject):
    form = subject.get("form") if isinstance(subject, dict) else subject
    return not state.get("disabled") and (not state.get("products") or not form or form in state["products"]) and not (state.get("appraisal") and isinstance(subject, dict) and not subject.get("collateral"))


def forward_edges(state):
    state = state or {}
    edges = [{"to": action.get("to"), "kind": action.get("kind"), "actionId": action.get("id")} for action in state.get("actions", []) if KINDS.get(action.get("kind"), {}).get("forward")]
    if state.get("type") == "offer" and obj(state.get("offer")).get("onAccept"):
        edges.append({"to": state["offer"]["onAccept"], "kind": "accept", "actionId": None})
    return edges


def resolve_state(definition, id, subject):
    seen = set()
    state = state_by_id(definition, id)
    while state and not applies_to(state, subject) and state["id"] not in seen:
        seen.add(state["id"])
        skip = next((action for action in state.get("actions", []) if action.get("kind") == "move"), None)
        state = state_by_id(definition, skip.get("to")) if skip else None
    return state


def resolve_return(definition, id, subject):
    seen = set()
    state = state_by_id(definition, id)
    while state and not applies_to(state, subject) and state["id"] not in seen:
        seen.add(state["id"])
        before = [entry for entry in definition.get("states", []) if entry.get("id") != state["id"] and any(edge["to"] == state["id"] for edge in forward_edges(entry))]
        state = before[0] if len(before) == 1 else None
    return state


def state_documents(state, definition=None):
    if not state or state.get("type") == "final":
        return []
    if isinstance(state.get("documents"), list):
        return state["documents"]
    if state.get("type") == "offer":
        return [{"kind": "offer_letter", "required": False}]
    after = any(entry.get("type") == "offer" and obj(entry.get("offer")).get("onAccept") == state.get("id") for entry in (definition or {}).get("states", []))
    return [{"kind": "loan_agreement", "required": False}] if after else []


def analyze(definition):
    states = definition.get("states", [])
    problems, order = [], []
    colour, seen_phases, recommended = {}, {}, {}
    reached = set()

    def visit(id, trail):
        if colour.get(id) == "done":
            return
        if colour.get(id) == "active":
            loop = [(state_by_id(definition, key) or {}).get("label") or key for key in trail[trail.index(id):]]
            problems.append({"stateId": id, "message": f"These states loop back on each other: {' → '.join([*loop, loop[0]])}. Use a Return action to send a case back."})
            return
        state = state_by_id(definition, id)
        if not state:
            return
        colour[id] = "active"
        for edge in forward_edges(state):
            visit(edge["to"], [*trail, id])
        colour[id] = "done"
        order.insert(0, id)

    if definition.get("start"):
        visit(definition["start"], [])
    for state in states:
        visit(state.get("id"), [])
    has_cycle = bool(problems)
    if not has_cycle:
        for product in PRODUCTS:
            def walk(id, phase, after_recommend, path):
                state = resolve_state(definition, id, product) or state_by_id(definition, id)
                if not state or state["id"] in path:
                    return
                reached.add(state["id"])
                if state.get("type") == "final":
                    return
                if state["id"] in PROTOTYPE_KEYS:
                    # Node's plain-object phase map inherits these entries. Keep its
                    # failure until an owner-approved correction exists.
                    raise TypeError("seenPhases[state.id].add is not a function")
                phases = seen_phases.setdefault(state["id"], [])
                if phase not in phases:
                    phases.append(phase)
                recommendations = recommended.setdefault(state["id"], set())
                recommendations.add(after_recommend)
                for edge in forward_edges(state):
                    next_phase, next_recommend = phase, after_recommend
                    if edge["kind"] == "approve":
                        next_phase, next_recommend = "decided", False
                    elif edge["kind"] == "accept":
                        next_phase, next_recommend = "accepted", False
                    elif edge["kind"] == "recommend":
                        next_recommend = True
                    walk(edge["to"], next_phase, next_recommend, path | {state["id"]})
            if definition.get("start"):
                walk(definition["start"], "review", False, set())
    phases, categories = {}, {}
    for state in states:
        id = state.get("id")
        if state.get("type") == "final":
            categories[id] = FINALS.get(id, {}).get("outcome") or state.get("outcome") or "declined"
            continue
        if id in PROTOTYPE_KEYS and id not in seen_phases:
            raise TypeError("(seenPhases[state.id] || []) is not iterable")
        seen = seen_phases.get(id, [])
        if len(seen) > 1:
            labels = " and ".join(PHASES[phase].lower() for phase in seen)
            problems.append({"stateId": id, "message": f"“{state.get('label')}” can be reached both {labels}. A state belongs to one part of the journey."})
        phase = seen[0] if seen else "review"
        phases[id] = phase
        categories[id] = ("submitted" if id == definition.get("start") else "pending_approval" if recommended.get(id) == {True} else "in_review") if phase == "review" else "approved" if phase == "decided" else "accepted"
    return {"phases": phases, "categories": categories, "order": [id for id in order if (state_by_id(definition, id) or {}).get("type") != "final"] + [id for id in order if (state_by_id(definition, id) or {}).get("type") == "final"], "reached": reached, "problems": problems, "hasCycle": has_cycle}


def reachable_from(definition, id):
    found, stack = set(), [id]
    while stack:
        for edge in forward_edges(state_by_id(definition, stack.pop())):
            if edge["to"] not in found:
                found.add(edge["to"])
                stack.append(edge["to"])
    return found


def sanitize(input):
    input = obj(input)

    def unique_id(wanted, taken, fallback):
        base = re.sub(r"[^a-z0-9]+", "_", unicodedata.normalize("NFKD", js_string(wanted).lower())).strip("_")[:40] or fallback
        id, n = base, 2
        while id in taken:
            id, n = f"{base}_{n}", n + 1
        taken.add(id)
        return id

    checks, check_keys = [], set()
    for raw in array(input.get("checklist"))[:30]:
        check = obj(raw)
        checks.append({"key": unique_id(check.get("key") or check.get("label") or "", check_keys, "check"), "label": text(check.get("label"), 80), "hint": text(check.get("hint"), 200), "requiredToApprove": js_truthy(check.get("requiredToApprove"))})
    taken = set(FINALS)
    raw_states = [obj(state) for state in array(input.get("states"))[:40]]
    ids = [state["id"] if isinstance(state.get("id"), str) and state["id"] in FINALS else unique_id(state.get("id") or state.get("label") or "", taken, "state") for state in raw_states]
    states = []
    for id, raw in zip(ids, raw_states):
        system = id in FINALS
        kind = "final" if system else raw.get("type") if known_key(raw.get("type"), {"work": True, "offer": True}) else "work"
        products = [item for item in array(raw.get("products")) if item in PRODUCTS]
        state = {"id": id, "label": text(raw.get("label"), 60), "description": text(raw.get("description"), 300), "type": kind,
                 "roles": unique([role for role in array(raw.get("roles")) if isinstance(role, str) and re.fullmatch(r"[a-z0-9_]{1,40}", role)]),
                 "products": [] if len(products) == len(PRODUCTS) else unique(products),
                 "requiredChecks": unique([key for key in array(raw.get("requiredChecks")) if isinstance(key, str) and key in check_keys]),
                 **{key: js_truthy(raw.get(key)) for key in ("askApplicant", "appraisal", "handToLms", "trackProgress")}, "actions": []}
        if js_truthy(raw.get("stageLabel")):
            state["stageLabel"] = text(raw["stageLabel"], 60)
        if kind == "work" and raw.get("work") in ("terms", "underwriting"):
            state["work"] = raw["work"]
        if js_truthy(raw.get("disabled")) and not system:
            state["disabled"] = True
        if kind == "offer":
            state["offer"] = {"onAccept": text(obj(raw.get("offer")).get("onAccept"), 60)}
        if kind != "final" and isinstance(raw.get("documents"), list):
            state["documents"] = [{"kind": entry["kind"], "required": js_truthy(entry.get("required"))} for item in raw["documents"][:10] if isinstance((entry := obj(item)).get("kind"), str) and re.fullmatch(r"[a-z][a-z0-9_]{1,39}", entry["kind"])]
        action_ids = set()
        if kind != "final":
            for item in array(raw.get("actions"))[:12]:
                action = obj(item)
                options = obj(action.get("options"))
                clean = {"id": unique_id(action.get("id") or action.get("label") or "", action_ids, "action"), "label": text(action.get("label"), 60),
                         "kind": action.get("kind") if known_key(action.get("kind"), KINDS) else "move", "to": text(action.get("to"), 60),
                         "options": {**{key: True for key in ("claim", "requireNote", "fourEyes", "singleStep") if js_truthy(options.get(key))}, "checks": unique([key for key in array(options.get("checks")) if isinstance(key, str) and key in check_keys])}}
                if action.get("permission") in PERMISSIONS:
                    clean["permission"] = action["permission"]
                state["actions"].append(clean)
        states.append(state)
    return {"start": text(input.get("start"), 60), "checklist": checks, "states": states}


def validate(definition, *, roles=None, document_kinds=None):
    errors, warnings = [], []
    states = array(definition.get("states"))

    def add(message, state=None, action=None, warning=False):
        (warnings if warning else errors).append({"message": message, "stateId": state, "actionId": action})

    if not states:
        add("The workflow has no states.")
        return {"errors": errors, "warnings": warnings, "phases": {}, "categories": {}, "order": []}
    ids = set()
    for state in states:
        id, label = state.get("id"), state.get("label", "")
        if not id:
            add("A state has no id.")
        elif id in ids:
            add(f"Two states share the id “{id}”.", id)
        ids.add(id)
        if js_length(js_trim(js_string(label) if js_truthy(label) else "")) < 2:
            add("Every state needs a name.", id)
        if not known_key(state.get("type"), {"work": True, "offer": True, "final": True}):
            add(f"“{label}” has an unknown type.", id)
    for id, meta in FINALS.items():
        state = state_by_id(definition, id)
        if state is None:
            add(f"The “{meta['label']}” end is missing. Every workflow keeps it.")
        elif state.get("type") != "final":
            add(f"“{state.get('label')}” must stay a final state.", id)
    for state in states:
        if state.get("type") == "final" and state.get("id") not in FINALS:
            add(f"“{state.get('label')}”: only the built-in ends can be final. Rename one of them instead.", state.get("id"))
    start = state_by_id(definition, definition.get("start"))
    if start is None:
        add("Choose the state new applications start in.")
    else:
        id = start.get("id")
        if start.get("type") != "work":
            add("New applications must start in an in-progress state.", id)
        if start.get("products"):
            add("The start state must apply to every loan product.", id)
        if start.get("appraisal"):
            add("The start state must apply to every loan, with collateral or without.", id)
        if start.get("disabled"):
            add(f"Applications start in “{start.get('label')}”, so it can’t be turned off. Start them in another state first.", id)
    check_keys = {check.get("key") for check in definition.get("checklist", [])}
    role_list = [{"key": role} if isinstance(role, str) else role for role in roles] if roles is not None else None
    by_role = {role["key"]: role for role in role_list or []}
    by_kind = {kind["key"]: kind for kind in document_kinds} if document_kinds is not None else None

    def kind_label(key):
        return ((by_kind or {}).get(key) or {}).get("label") or TEMPLATE_LABELS.get(key) or key

    offers = [state for state in states if state.get("type") == "offer"]
    for state in states:
        id, label = state.get("id"), state.get("label", "")
        if state.get("type") == "final":
            if state.get("documents"):
                add(f"“{label}” is an end: it can’t send documents.", id)
            if state.get("actions"):
                add(f"“{label}” is an end: it can’t have actions.", id)
            if state.get("products"):
                add(f"“{label}” is an end and applies to every product.", id)
            if state.get("disabled"):
                add(f"“{label}” is an end: it can’t be turned off.", id)
            continue
        actions = state.get("actions", [])
        action_ids = set()
        for action in actions:
            aid, alabel = action.get("id"), action.get("label", "")
            kind = KINDS.get(action.get("kind"), {} if action.get("kind") in PROTOTYPE_KEYS else None)
            if not aid or aid in action_ids:
                add(f"“{label}” has two actions with the same id.", id, aid)
            action_ids.add(aid)
            if kind is None:
                add(f"“{label}” has an action of an unknown kind.", id, aid)
                continue
            if js_length(js_trim(js_string(alabel) if js_truthy(alabel) else "")) < 2:
                add(f"An action in “{label}” needs a name.", id, aid)
            target = state_by_id(definition, action.get("to"))
            if target is None:
                add(f"“{alabel or kind.get('label', 'undefined')}” in “{label}” goes nowhere. Choose where it sends the case.", id, aid)
                continue
            if kind.get("to") and action.get("to") != kind["to"]:
                name = (state_by_id(definition, kind["to"]) or {}).get("label") or kind["to"]
                add(f"“{alabel}” must lead to “{name}”.", id, aid)
            if not kind.get("to") and target.get("type") == "final":
                add(f"“{alabel}” can’t end the case. Use a Reject or Mark as paid out action for that.", id, aid)
            if target.get("id") == id:
                add(f"“{alabel}” in “{label}” leads back to the same state.", id, aid)
            if action.get("kind") == "return" and target.get("disabled") and not resolve_return(definition, target["id"], None):
                add(f"“{alabel}” in “{label}” sends cases back to “{target.get('label')}”, which is turned off, and no single state comes before it to go back to instead.", id, aid)
            for key in obj(action.get("options")).get("checks", []):
                if key not in check_keys:
                    add(f"“{alabel}” needs a checklist item that no longer exists.", id, aid)
        for key in state.get("requiredChecks", []):
            if key not in check_keys:
                add(f"“{label}” needs a checklist item that no longer exists.", id)
        sent = set()
        for entry in state.get("documents", []):
            key = entry.get("kind")
            if key in sent:
                add(f"“{label}” sends “{kind_label(key)}” twice.", id)
            sent.add(key)
            if by_kind is None:
                continue
            kind = by_kind.get(key)
            if not kind:
                add(f"“{label}” sends a document that no longer exists. Take it off this state.", id)
            elif kind.get("retired"):
                add(f"“{label}” sends “{kind.get('label')}”, which is retired. Take it off this state, or bring it back in Settings → Documents.", id)
        if role_list is not None:
            for key in state.get("roles", []):
                if key not in by_role:
                    add(f"“{label}” names a role that no longer exists.", id, warning=True)
                    continue
                role = by_role[key]
                for gap in missing_for_state(role, state):
                    names = " or ".join(f"“{name}”" for name in gap["actions"])
                    add(f"“{role.get('label') or key}” works on “{label}” but can’t {names}: the role lacks “{gap['label']}”. Untick it here, or give it that permission in Team → Roles.", id)
        if not forward_edges(state):
            add(f"“{label}” has no way forward. Add an action that moves the case on.", id)
        if state.get("type") == "offer":
            accepted = state_by_id(definition, obj(state.get("offer")).get("onAccept"))
            if accepted is None:
                add(f"“{label}”: choose where a case goes once the customer accepts.", id)
            elif accepted.get("type") != "work":
                add(f"“{label}”: after acceptance a case goes to an in-progress state (payout comes from there).", id)
        moves = sum(action.get("kind") == "move" for action in actions)
        if state.get("disabled") and state.get("type") == "offer":
            add(f"“{label}” is the offer: it can’t be turned off, because an offer has no way to pass a case on without the customer.", id)
        elif state.get("disabled") and moves != 1:
            add(f"“{label}” is turned off, so cases pass straight through it by its Move action. It needs exactly one.", id)
        elif state.get("products") and len(state["products"]) < len(PRODUCTS) and moves != 1:
            add(f"“{label}” is for some loans only, so it needs exactly one Move action: the way other loans go past it.", id)
        elif state.get("appraisal") and moves != 1:
            add(f"“{label}” is only for loans with collateral, so it needs exactly one Move action: the way unsecured loans go past it.", id)
    if len(offers) > 1:
        add("A workflow can have one offer state.", offers[1].get("id"))
    for work, message in (("terms", "Only one stage can set the loan terms."), ("underwriting", "Only one stage can do the underwriting checks.")):
        doing = [state for state in states if state.get("work") == work and state.get("type") != "final" and not state.get("disabled")]
        for product in PRODUCTS:
            clash = [state for state in doing if applies_to(state, product)]
            if len(clash) > 1:
                add(message, clash[1].get("id"))
                break
    decided = set()
    for state in states:
        for action in state.get("actions", []):
            if action.get("kind") in ("recommend", "approve") and state_by_id(definition, action.get("to")) is not None:
                decided.add(action["to"])
                decided.update(reachable_from(definition, action["to"]))
    late = next((state for state in states if state.get("work") == "terms" and not state.get("disabled") and state.get("id") in decided), None)
    if late is not None:
        add("The loan terms must be set before the credit decision.", late.get("id"))
    analysis = analyze(definition)
    for problem in analysis["problems"]:
        add(problem["message"], problem["stateId"])
    if not analysis["hasCycle"]:
        for state in states:
            id, label = state.get("id"), state.get("label", "")
            if state.get("type") == "final" or state.get("disabled"):
                continue
            phase = analysis["phases"].get(id)
            if id not in analysis["reached"]:
                add(f"“{label}” can’t be reached from the start.", id)
            for action in state.get("actions", []):
                target = state_by_id(definition, action.get("to"))
                if target is None:
                    continue
                aid, alabel, kind = action.get("id"), action.get("label", ""), action.get("kind")
                if kind == "recommend" and phase != "review":
                    add(f"“{alabel}”: a recommendation belongs before the decision.", id, aid)
                if kind == "approve" and phase != "review":
                    add(f"“{alabel}”: the case is already approved here.", id, aid)
                if kind == "reject" and phase != "review":
                    add(f"“{alabel}”: after approval a case is withdrawn, not rejected.", id, aid)
                if kind == "pay_out" and phase == "review":
                    add(f"“{alabel}”: a loan is paid out only after it is approved.", id, aid)
                if kind == "return":
                    back = resolve_return(definition, target.get("id"), None) if target.get("disabled") else target
                    if back is None:
                        continue
                    if back.get("id") == id:
                        add(f"“{alabel}” in “{label}” leads back to the same state.", id, aid)
                    elif id not in reachable_from(definition, back.get("id")):
                        add(f"“{alabel}” must send the case back to an earlier state.", id, aid)
                    elif analysis["phases"].get(back.get("id")) != phase:
                        add(f"“{alabel}” can’t go back past the decision: the offer, signatures and LMS hand-off can’t be undone.", id, aid)
            if state.get("type") == "offer" and phase != "decided":
                add(f"“{label}” must come right after an Approve action.", id)
            for entry in state.get("documents", []):
                if entry.get("kind") in TEMPLATE_LABELS and phase == "review":
                    add(f"“{label}”: the {kind_label(entry['kind']).lower()} is made once the loan is approved, so it can only be sent from the offer or after it.", id)
            if state.get("askApplicant") and phase != "review":
                add(f"“{label}”: the applicant can only be asked for more before the decision.", id)
    return {"errors": errors, "warnings": warnings, **{key: analysis[key] for key in ("phases", "categories", "order")}}
