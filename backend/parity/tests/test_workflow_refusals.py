"""POST /applications/{id}/actions: the refusals every action type shares — a stale version,
the wrong role, a case someone else holds, and a hidden case (404, never 403)."""

from harness import db

from tests import _workflow_helpers as h

# A body for each of the 19 action types that would get past its own input checks.
ACTIONS = {
    "transition": {"actionId": "appraised"},
    "start_review": {},
    "recommend": {"verdict": "approve", "rationale": "Affordable and well documented."},
    "decide": {"verdict": "approve", "rationale": "Agreed."},
    "mark_disbursed": {},
    "complete_stage": {"stage": "appraisal"},
    "reopen_stage": {"stage": "appraisal", "reason": "Look again."},
    "assign": {},
    "take": {},
    "note": {"message": "Called the applicant."},
    "check": {"check": "identity", "done": True, "note": "Seen in branch."},
    "request_info": {"message": "Please send a clearer NRC copy."},
    "cancel_request": {"reason": "Not needed."},
    "save_terms": {},
    "record_acceptance": {"code": "000000", "signature": h.SIGNATURE},
    "approve_offer": {},
    "withdraw": {"reason": "Changed their mind."},
    "issue_offer": {},
    "leave_pre_approval": {"rationale": "Needs the full review."},
}


def _try_every_action(api, case_id, version, expected):
    """Every action type once; `version` None reads the case's current one each time (some
    actions here succeed and move it on)."""
    seen = {}
    # Assigning (to themselves) can succeed and make them the holder: it goes last.
    for action, body in sorted(ACTIONS.items(), key=lambda item: item[0] == "assign"):
        r = h.act(api, case_id, action, version=version, expect=None, **body)
        seen[action] = (r.status_code, r.json().get("code"))
    assert seen == expected


def test_a_stale_version_is_refused_for_every_action(anon, signed_in):
    admin, officer = signed_in("admin"), signed_in("loan_officer")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    h.to_appraisal(officer, cid)
    stale = {action: (409, "stale") for action in ACTIONS}
    # The customer's code is checked before the case is read (handlers/workflow.js act).
    stale["record_acceptance"] = (400, "invalid_code")
    _try_every_action(officer, cid, 0, stale)
    after = officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK).json()
    assert after["application"]["version"] == 1


def test_the_stale_message_asks_for_a_refresh(anon, signed_in):
    admin, officer = signed_in("admin"), signed_in("loan_officer")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    r = h.act(officer, cid, "start_review", version=7, expect=409).json()
    assert r == {"code": "stale", "message": "Someone else has updated this case. Refresh to see their changes before you continue."}
    # A version sent as a string still counts (Number(body.version)).
    h.act(officer, cid, "start_review", version="0")


def test_someone_who_does_not_hold_the_case_is_refused(anon, signed_in):
    """The officer holds the case at Appraisal; the sales manager works the stage but hasn't taken it."""
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    h.to_appraisal(officer, cid)
    _try_every_action(manager, cid, None, {
        "transition": (403, "not_taken"),
        "start_review": (409, "invalid_state"),
        "recommend": (409, "stages_incomplete"),
        "decide": (409, "invalid_state"),
        "mark_disbursed": (409, "invalid_state"),
        "complete_stage": (400, "invalid_input"),
        "reopen_stage": (403, "not_taken"),
        "assign": (200, None),
        "take": (409, "taken"),
        "note": (200, None),
        "check": (403, "not_taken"),
        "request_info": (403, "not_taken"),
        "cancel_request": (403, "not_taken"),
        "save_terms": (403, "not_taken"),
        "record_acceptance": (400, "invalid_code"),
        "approve_offer": (403, "not_taken"),
        "withdraw": (403, "not_taken"),
        "issue_offer": (403, "not_taken"),
        "leave_pre_approval": (403, "not_taken"),
    })


def test_a_role_that_does_not_work_the_stage_reads_but_cannot_change(anon, signed_in):
    """The legal officer worked the case at Underwriting (a comment), so still sees it at the
    credit decision, read-only: every change is refused."""
    admin, officer, legal = signed_in("admin"), signed_in("loan_officer"), signed_in("legal_officer")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    h.to_underwriting(officer, cid)
    document = case["documents"][0]["id"]
    legal.post(h.case_path(cid, "/verifications/comments"), json={"target": "document", "id": document, "text": "Looks fine."},
               record=False, expect=200)
    h.verify_documents(officer, cid, case)
    h.setup_act(officer, cid, "transition", actionId="underwritten")
    seen = legal.get(h.case_path(cid), expect=200, mask=h.CASE_MASK).json()
    assert seen["workflow"]["readOnly"] is True and seen["application"]["state"] == "decision"
    version = seen["application"]["version"]
    expected = {action: (403, "read_only") for action in ACTIONS}
    expected.update({"note": (403, "forbidden"), "withdraw": (403, "not_taken"), "record_acceptance": (403, "forbidden")})
    _try_every_action(legal, cid, version, expected)


def test_a_case_at_a_stage_the_role_never_works_is_hidden(anon, signed_in):
    """Not found, never forbidden: the legal officer only sees cases at Underwriting."""
    admin, legal = signed_in("admin"), signed_in("legal_officer")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    r = legal.get(h.case_path(cid), expect=404).json()
    assert r == {"code": "not_found", "message": "Application not found."}
    h.act(legal, cid, "note", version=0, expect=404, message="Hello there.")
    h.act(legal, cid, "take", version=0, expect=404)
    legal.get(h.case_path(cid, "/facts"), expect=403)
    legal.post(h.case_path(cid, "/verifications"), json={"target": "document", "id": case["documents"][0]["id"], "status": "verified"},
               expect=404)


def test_a_case_out_of_scope_is_hidden(anon, signed_in):
    """A DSA sees only what they brought in or were assigned."""
    admin, dsa = signed_in("admin"), signed_in("dsa")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    dsa.get(h.case_path(cid), expect=404)
    h.act(dsa, cid, "note", version=0, expect=404, message="Hello there.")


def test_ids_that_are_not_case_ids(signed_in):
    officer = signed_in("loan_officer")
    officer.post("/api/v1/applications/not-a-uuid/actions", json={"action": "note", "version": 0, "message": "Hello."}, expect=404)
    officer.post("/api/v1/applications/00000000-0000-4000-8000-000000000000/actions",
                 json={"action": "note", "version": 0, "message": "Hello."}, expect=404)


def test_signed_out_and_customers_are_refused(anon, signed_in):
    admin = signed_in("admin")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    r = h.act(anon, cid, "note", version=0, expect=401, message="Hello there.").json()
    assert r["code"] == "unauthenticated"
    customer = signed_in("customer")
    h.act(customer, cid, "note", version=0, expect=403, message="Hello there.")


def test_an_unknown_action(anon, signed_in):
    admin, officer = signed_in("admin"), signed_in("loan_officer")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    h.act(admin, cid, "fly_to_the_moon", version=0, expect=400)
    h.act(admin, cid, "transition", version=0, expect=400, actionId="no_such_action")
    # Not the holder: the hold check comes first for an unknown move.
    h.act(officer, cid, "transition", version=0, expect=403, actionId="no_such_action")


def test_staff_with_a_branch_pick_up_an_unbranched_case(anon, signed_in):
    """The first staff member with a branch to act on a case with none claims it for their branch
    (a note never does)."""
    admin = signed_in("admin")
    admin.put("/api/v1/settings/branches", json={"list": [{"id": "lusaka", "name": "Lusaka Main", "active": True}]},
              record=False, expect=200)
    conn = db.connect()
    conn.execute("UPDATE users SET branch_id = 'lusaka' WHERE email = %s", ("officer@parity.test",))
    officer = signed_in("loan_officer")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    r = h.act(officer, cid, "note", version=0, message="Called the applicant.").json()
    assert r["application"]["branchId"] is None
    r = h.act(officer, cid, "start_review").json()
    assert r["application"]["branchId"] == "lusaka"
    assert [e["message"] for e in r["events"][:2]] == ["Picked up by Lusaka Main", "Review started"]
    assert r["events"][0]["detail"] == {"from": None, "to": "lusaka"}
