"""Bureau normalization and identities against Node; SOAP tests use only loopback."""
import copy
import datetime as dt
import itertools

import pytest

from applications import crb_normalize as n, crb_provider as p, partners
from tests import golden
from .test_application_helpers import node

MODULE = "test_crb_compat"


def test_bureau_report_normalization_commitments_and_fingerprints_match_node():
    account = {"accountStatus": "Active", "balanceAmount": "12,345.67", "scheduledPaymentAmount": "789.55", "arrearAmount": "150.25", "arrearDays": "17"}
    samples = [{}, {"responseCode": 9}, {"reportData": {}}, {"personalProfile": {"nationalID": "123456 78 9", "otherNames": "Ada", "surname": "Banda"}, "scoreOutput": {"CreditScore": "650", "CreditGrade": "A", "ProbabilityOfDefault": "0.015", "reasonCodeAARC1": "N/A"}, "header": {"requestNumber": "R1", "reportDate": "2026-12-07"}, "accountList": account},
               {"reportData": {"personalProfile": {"nationalId": "654321/10/1", "surname": "Banda"}, "scoreOutput": {"positiveScore": "0", "scoreBand": "Medium"}, "accountList": [account, {**account, "accountStatus": "Written off"}, {**account, "disputed": " TRUE "}, {**account, "accountStatus": "Closed", "arrearAmount": "-"}], "recentEnquiryList": [{"enquiryDate": f"2026-{month:02d}-01", "index": index} for index, month in enumerate([1, 12, 3] * 50)]}},
               {"personalProfile": {"fullName": "Full Name", "attributes": {"namespace": "irrelevant"}}, "accountList": [{**account, "accountStatus": "unknown", "balanceAmount": 101}, {**account, "accountStatus": "unknown", "balanceAmount": 100}, None], "addressList": [], "physicalAddressList": [{"address": "Ignored because an explicit empty list is present"}]}]
    script = "import {buildStoredReport} from './api/_lib/crb/normalize.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(raw=>buildStoredReport(raw,{nrc:'123456/78/9'}))));"
    actual = [n.build_stored_report(sample, {"nrc": "123456/78/9"}) for sample in samples]
    for source, _, expected in golden.expectations(MODULE, "stored-report", samples, lambda: node(script, samples)):
        assert actual == expected, source
    values = [None, "N/A", "#N/A", " - ", "-", "—", "NOT AVAILABLE", "UNSPECIFIED", " N/A ", "1,234.55", "1.2.3", False, [], {}, "123456-78-9", " 123456 / 78 / 9 "]
    script = "import {safeStr,safeNumber,safeInt,formatNrc} from './api/_lib/crb/normalize.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>[safeStr(x),safeNumber(x),safeInt(x),formatNrc(x)])));"
    actual = [[n.safe_str(value), n.safe_number(value), n.safe_int(value), n.format_nrc(value)] for value in values]
    for source, _, expected in golden.expectations(MODULE, "safe-values-and-nrc", values, lambda: node(script, values)):
        assert actual == expected, source


def test_demo_report_and_bureau_identity_match_node():
    samples = [{"loanType": form, "data": {"personalInfo": {"nrc": nrc, "firstName": " Ada ", "middleName": " C ", "surname": " Banda ", "birthDate": "1990-01-01"}, "employmentInfo": {"nationality": nationality}, "directorInfo": {"applicantNrc": nrc, "applicantFirstName": " Ada ", "applicantLastName": " Banda ", "applicantNationality": nationality}}} for form, nationality, nrc in itertools.product(("personal", "business"), ("Zambia", "Malawi"), ("123456/78/9", "123456 78 9", "bad", ""))]
    script = """
import {identityFor} from './api/_lib/crb/identity.js';import {crbProviderFor} from './api/_lib/crb/index.js';let s='';for await(const c of process.stdin)s+=c;const results=[];
for(const x of JSON.parse(s)){try{const identity=identityFor(x);results.push({identity,report:await crbProviderFor({provider:'demo'}).fetchReport(identity)})}catch(e){results.push({error:e.message,code:e.code,status:e.status})}}console.log(JSON.stringify(results));
"""
    actual = []
    for sample in samples:
        try:
            identity = p.identity_for(sample)
            actual.append({"identity": identity, "report": p.demo_report(identity)})
        except Exception as error:
            actual.append({"error": str(error), "code": error.code, "status": error.status})
    for source, _, expected in golden.expectations(MODULE, "demo-report-and-identity", samples, lambda: node(script, samples)):
        assert actual == expected, source


def test_partner_csv_and_preapproval_refusals_match_node():
    samples = [None, "", "Name,Employee number\nAda,EMP1", '\ufeffNRC;Employee No.;Full Name\r\n 123456 / 78 / 9 ;E1;"Banda, Ada"\r\n123456/78/9;E2;Duplicate\r\nbad;E3;No\r\n654321/10/1;;"A ""quoted"" name"\n', 'nrc,name\n123456/78/9,"Multi\nline"\n', 'nrc,name\n123456/78/9,"Unclosed quote\n', 'nrc,nrc,name\nwrong,123456/78/9,Ada']
    expected = node("import {parseStaffCsv} from './src/config/partners.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(parseStaffCsv)));", samples)
    assert [partners.parse_staff_csv(sample) for sample in samples] == expected
    samples = [None, {"name": "Acme", "active": False}, {"name": "Acme", "active": True, "mouEndsOn": "2026-12-06"}, {"name": "Acme", "active": True, "mouEndsOn": "2026-12-07"}]
    expected = node("import {partnerActive,partnerInactiveReason} from './src/config/partners.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>[partnerActive(x,new Date('2026-12-07T10:00:00Z')),partnerInactiveReason(x,new Date('2026-12-07T10:00:00Z'))])));", samples)
    assert [[partners.partner_active(sample, dt.date(2026, 12, 7)), partners.partner_inactive_reason(sample, dt.date(2026, 12, 7))] for sample in samples] == expected
