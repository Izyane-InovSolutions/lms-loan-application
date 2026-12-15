"""LMS prefill mapping and recency ordering against the shared JavaScript module."""
from applications import prefill as p
from .test_application_helpers import node


def test_prefill_blank_populated_and_director_fields_match_node():
    samples = [{}, {"first_name": "Ada", "middle_name": None, "last_name": "Banda", "phone": "+260 971234567", "next_of_kin_phone": "0971234567", "national_registration_card": "123456/10/1", "email": "fixture@parity.test", "nationality": "Zambia", "amount": 99999, "tenure": 36,
        "company_name": "Fixture Ltd", "applicant_first_name": "Ada", "applicant_middle_name": "Jo", "applicant_last_name": "Banda", "applicant_phone": "260971234567", "applicant_position": "Director", "next_of_kin_relationship": "Sibling", "directors": [{"director_name": "One", "director_phone": 971234567, "director_email": "one@parity.test", "national_registration_card": "123"}, {}]}]
    rows = [{"application_type": "Personal Loan", "modified": "2026-12-01", "name": "older"}, {"application_type": "Personal Loan", "creation": "2026-12-07", "name": "newer"}, {"application_type": "Business Loan", "application_date": "2026-12-06", "name": "business"}]
    script = "import {mapApplicationToFormState,selectLatestApplication} from './frontend/src/domain/applicationPrefillMapper.js';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);console.log(JSON.stringify({mapped:x.samples.flatMap(a=>['personal','business'].map(f=>mapApplicationToFormState(a,f))),latest:['personal','business'].map(f=>selectLatestApplication(x.rows,f))}));"
    assert {"mapped": [p.map_to_form(application, form) for application in samples for form in ("personal", "business")], "latest": [p.select_latest(rows, form) for form in ("personal", "business")]} == node(script, {"samples": samples, "rows": rows})
