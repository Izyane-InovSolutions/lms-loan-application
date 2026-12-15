"""Stage permissions and case holders against the Node workflow engine."""
import itertools

from tests import golden
from workflow import runtime as w

MODULE = "test_case_visibility"


def test_stage_permissions_holders_and_branch_claims_match_node():
    states = [None, {"id": "closed", "type": "final"}, {"id": "offer", "type": "offer"}, {"id": "review", "type": "work", "work": "terms", "actions": []}, {"id": "underwrite", "type": "work", "work": "underwriting", "roles": ["legal_officer", "loan_officer"]}, {"id": "decide", "type": "work", "actions": [{"id": "a", "kind": "approve"}]}, {"id": "custom", "type": "work", "actions": [{"id": "a", "kind": "move", "permission": "custom.permission"}]}]
    viewers = [{"id": "person", "role": role, "permissions": permissions, "scope": "all", "branchId": "lusaka"} for role, permissions in (
        ("admin", []), ("legal_officer", ["legal.verify"]), ("loan_officer", ["cases.work", "cases.recommend"]), ("approver", ["cases.decide"]), ("offer_officer", ["offers.record"]), ("custom", ["custom.permission"]), ("customer", []))]
    cases = [{"id": "case", "status": "in_review", "state": "review", "assignedOfficer": officer, "stateAssignee": holder, "branchId": branch, "checks": {"legalHolder": {"id": "person", "state": "review"}}} for officer, holder, branch in itertools.product((None, "person", "other"), (None, "person"), (None, "lusaka"))]
    samples = [{"viewer": viewer, "state": state, "application": application, "definition": {"states": list(filter(None, states)) if underwriting else []}} for viewer, state, application, underwriting in itertools.product(viewers, states, cases, (True, False))]
    found = golden.expectations(MODULE, "stage-permissions-holders-branches", samples, None, input_digest=True)
    for source, _, expected in found:
        for index, sample in enumerate(samples):
            viewer, state, case, definition = (sample[key] for key in ("viewer", "state", "application", "definition"))
            assert {"stage": w.works_on_stage(viewer, state, definition), "work": w.works_on(viewer, state), "holder": w.case_holder(case, state), "holds": w.holds_case(viewer, case, state), "legal": w.legal_only(viewer), "legalHolder": w.legal_holder_of(case), "branch": w.claiming_branch(viewer, case, "take"), "noteBranch": w.claiming_branch(viewer, case, "note"), "sees": w.sees_branch(viewer, case["branchId"])} == expected[index], f"{index} ({source})"
