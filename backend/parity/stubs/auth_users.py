"""The institution's customer records platform (KYC), in the "standard" format of
src/config/kyc.js: GET /customers/lookup?id_type=…&id_number=… answering
{found: true, customer: {…}} or 404. Point the backend here with PUT /api/v1/settings/kyc
(tests/_auth_helpers.py: KYC_SETTINGS), base URL <STUB_URL>/kyc.

The ID decides the answer:
    111111/11/1   a full record, with a mobile number and an email
    222222/22/2   a record with no contact on it
    333333/33/3   the platform fails (500)
    444444/44/4   the platform answers 200 with something that isn't JSON
    ZN123456      (passport) a full record
    anything else not found (404)
"""

from harness.stubs import route

RECORDS = {
    "111111/11/1": {
        "first_name": "Zawadi",
        "other_name": "",
        "surname": "Phiri",
        "mobile_number": "0971 234 567",
        "email": "Zawadi.Phiri@Example.com",
        "gender": "female",
        "marital_status": "Married",
        "dob": "14/03/1990",
        "nationality": "Zambian",
        "residential_address": "Plot 12, Kabulonga, Lusaka",
        "employer_name": "Zambia Breweries",
        "employment_type": "Salaried",
        "next_of_kin": "Mapalo Phiri",
        "next_of_kin_contact": "+260 966 000 111",
        "next_of_kin_relationship": "Husband",
    },
    "222222/22/2": {"first_name": "Nobody", "surname": "Reachable"},
    "ZN123456": {"first_name": "Tafadzwa", "surname": "Moyo", "email": "t.moyo@example.com"},
}


@route("GET", "/kyc/customers/lookup")
def customer_lookup(request):
    number = request.query.get("id_number", "")
    if number == "333333/33/3":
        return 500, {"error": "internal"}
    if number == "444444/44/4":
        return 200, "<html>maintenance</html>"
    record = RECORDS.get(number)
    if record is None:
        return 404, {"found": False}
    return 200, {"found": True, "customer": record}
