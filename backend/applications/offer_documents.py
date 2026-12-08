"""Offer/stage merge fields and immutable generated offer copies."""
import calendar
import datetime as dt
import hashlib
import logging
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from django.db import connection, transaction

from configuration.blob import put_blob
from configuration.rendering import lender_name, render_template
from configuration.templates import published, vocabulary
from core.json import dumps
from core.security._js import js_string, js_truthy
from core.settings_store import get_setting
from staff.db import fetch_all, fetch_one, now
from staff.views.users import js_to_number
from .collateral import describe_collateral
from .eligibility import price_loan, round2
from .guarantors import describe_guarantors
from .products import build_collateral_catalog, build_products, obj, product_for
from .records import add_event, application_row, find_application
from .terms import charge_amount, schedule_for, summarize_terms

log = logging.getLogger(__name__)
SCHEDULE_COLUMNS = [{"label": "No.", "align": "left", "share": .5}, {"label": "Due date", "align": "left", "share": 1.6}, {"label": "Instalment", "align": "right", "share": 1.2}, {"label": "Principal", "align": "right", "share": 1.2}, {"label": "Interest", "align": "right", "share": 1.2}, {"label": "Balance", "align": "right", "share": 1.3}]


def kwacha(value):
    value = js_to_number(value if js_truthy(value) else 0)
    return "K" + format(Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP), ",.2f")


def date_value(value):
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=dt.timezone.utc) if value.tzinfo is None else value
    if isinstance(value, dt.date):
        return dt.datetime.combine(value, dt.time(), tzinfo=dt.timezone.utc)
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=dt.timezone.utc) if "T" not in value else dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def long_date(value):
    if not js_truthy(value):
        return ""
    try:
        day = date_value(value).astimezone(ZoneInfo("Africa/Lusaka"))
        return f"{day.day} {calendar.month_name[day.month]} {day.year}"
    except (ValueError, TypeError, AttributeError):
        return "Invalid Date"


def offer_terms_of(application):
    return {"amount": js_to_number(application.get("approvedAmount") if application.get("approvedAmount") is not None else application.get("amount")),
            "tenure": js_to_number(application.get("approvedTenure") if application.get("approvedTenure") is not None else application.get("tenure")), "total": round2(js_to_number(application.get("totalRepayable") or 0))}


def terms_match(meta, application):
    current = offer_terms_of(application)
    previous = obj(meta).get("terms") or {"amount": js_to_number(application.get("amount")), "tenure": js_to_number(application.get("tenure")), "total": current["total"]}
    return previous.get("amount") == current["amount"] and previous.get("tenure") == current["tenure"]


def schedule_values(amount, tenure, product, application, at):
    terms = application.get("terms")
    if js_truthy(terms):
        rows = schedule_for(terms, terms.get("paidOutOn") or terms["effectiveDate"])
        header = f"Paid out on {long_date(terms['paidOutOn'])}:" if terms.get("paidOutOn") else f"If paid out on {long_date(terms['effectiveDate'])} (each date moves with the actual payout date):"
        lines = [f"{row['number']}. {long_date(row['due'])}: {kwacha(row['instalment'])} ({kwacha(row['balance'])} left after it)" for row in rows]
        return {"first_repayment_date": long_date(rows[0]["due"]) if rows else "", "repayment_schedule": "\n".join([header, *lines]),
            "repayment_schedule_table": {"note": header[:-1] + ".", "columns": SCHEDULE_COLUMNS,
                "rows": [[row["number"], long_date(row["due"]), *[kwacha(row[key]) for key in ("instalment", "principal", "interest", "balance")]] for row in rows],
                "totals": ["", "Total", *[kwacha(sum(row[key] for row in rows)) for key in ("instalment", "principal", "interest")], ""]}}
    if not product:
        return {"repayment_schedule": "", "first_repayment_date": ""}
    paid_out = application["status"] == "disbursed" and application.get("updatedAt")
    payout = date_value(paid_out) if paid_out else at
    price, balance = price_loan(amount, tenure, product), price_loan(amount, tenure, product)["total"]
    months = max(1, js_to_number(tenure) or 1)
    rows = []
    for index in range(int(months)):
        month = payout.year * 12 + payout.month - 1 + index + 1
        year, zero_month = divmod(month, 12)
        due = payout.replace(year=year, month=zero_month + 1, day=min(payout.day, calendar.monthrange(year, zero_month + 1)[1]))
        instalment = round2(balance) if index == months - 1 else price["monthly"]
        balance = round2(balance - instalment)
        rows.append({"number": index + 1, "due": due, "amount": instalment, "balance": max(0, balance)})
    header = f"Paid out on {long_date(payout)}:" if paid_out else f"If paid out on {long_date(payout)} (each date moves with the actual payout date):"
    share = round2(amount / len(rows))
    principal = [round2(amount - share * (len(rows) - 1)) if index == len(rows) - 1 else share for index in range(len(rows))]
    paid = sum(row["amount"] for row in rows)
    return {"first_repayment_date": long_date(rows[0]["due"]), "repayment_schedule": "\n".join([header, *[f"{row['number']}. {long_date(row['due'])}: {kwacha(row['amount'])} ({kwacha(row['balance'])} left after it)" for row in rows]]),
        "repayment_schedule_table": {"note": header[:-1] + ".", "columns": [*SCHEDULE_COLUMNS[:4], {"label": "Interest & fee", "align": "right", "share": 1.3}, SCHEDULE_COLUMNS[5]],
            "rows": [[row["number"], long_date(row["due"]), kwacha(row["amount"]), kwacha(principal[index]), kwacha(row["amount"] - principal[index]), kwacha(row["balance"])] for index, row in enumerate(rows)],
            "totals": ["", "Total", kwacha(paid), kwacha(amount), kwacha(paid - amount), ""]}}


def terms_values(terms, tenure):
    if not js_truthy(terms):
        return {"interest_rate": "", "interest_type": "", "calculation_method": "", "repayment_frequency": "", "effective_date": "", "number_of_instalments": js_string(tenure), "repayment_frequency_lower": "monthly", "charges": "", "total_charges": ""}
    summary = summarize_terms(terms)
    calculation = {"flat": "Flat", "reducing": "Reducing balance"}.get(terms["calculation"], "")
    frequency = {"monthly": "Monthly", "weekly": "Weekly", "fortnightly": "Fortnightly", "quarterly": "Quarterly"}.get(terms["frequency"], "")
    return {"interest": f"{js_string(terms['annualRate'])}% a year, {calculation.lower()}", "interest_amount": kwacha(summary["totalInterest"]), "facility_fee": kwacha(summary["totalCharges"]),
        "interest_rate": f"{js_string(terms['annualRate'])}% a year", "interest_type": {"fixed": "Fixed rate", "variable": "Variable rate"}.get(terms.get("interestType"), ""), "calculation_method": calculation,
        "repayment_frequency": frequency, "repayment_frequency_lower": frequency.lower(), "effective_date": long_date(terms["effectiveDate"]), "instalment": kwacha(summary["instalment"]), "monthly_instalment": kwacha(summary["instalment"]),
        "total_repayable": kwacha(summary["totalRepayable"]), "number_of_instalments": js_string(summary["periods"]), "charges": "\n".join(f"{charge.get('name', 'undefined')}: {kwacha(charge_amount(charge, terms['amount']))}" for charge in terms.get("charges") or []),
        "total_charges": kwacha(summary["totalCharges"]), "net_disbursed": kwacha(summary["netDisbursed"])}


def merge_values_data(application, *, approval, product, catalog, lender, at):
    amount, tenure = (application.get(approved) if application.get(approved) is not None else application[key] for approved, key in (("approvedAmount", "amount"), ("approvedTenure", "tenure")))
    price = price_loan(amount, tenure, product) if product else {"interest": 0, "fee": 0, "total": application["totalRepayable"], "monthly": application["monthlyInstalment"]}
    data, personal = obj(application.get("data")), application["loanType"] == "personal"
    info = obj(data.get("personalInfo" if personal else "directorInfo"))
    return {"customer_name": application["applicantName"], "customer_nrc": (info.get("nrc") or info.get("passportNumber") if personal else info.get("applicantNrc") or info.get("applicantPassportNumber")) or "", "customer_email": application["applicantEmail"],
        "customer_phone": "+260 " + js_string(application["applicantPhone"]) if js_truthy(application.get("applicantPhone")) else "", "customer_address": (obj(data.get("employmentInfo")).get("residentialAddress") if personal else info.get("applicantAddress") or obj(data.get("businessInfo")).get("registeredOffice")) or "",
        "company_name": application.get("companyName") or "", "reference": application["reference"], "product": product.get("name") if product else {"personal": "Personal loan", "business": "Business loan"}.get(application["loanType"], "Loan"),
        "collateral": describe_collateral(data, catalog) or "None", "guarantors": describe_guarantors(data) or "None", "amount": kwacha(amount), "tenure": f"{js_string(tenure)} {'month' if tenure == 1 else 'months'}",
        "interest": f"{js_string(round2(product['interestRate'] * 100))}% {'a month' if product.get('interestBasis') == 'month' else 'flat'}" if product else "", "interest_amount": kwacha(price["interest"]), "facility_fee": kwacha(price["fee"]),
        "total_repayable": kwacha(application.get("totalRepayable") if application.get("totalRepayable") is not None else price["total"]), "monthly_instalment": kwacha(application.get("monthlyInstalment") if application.get("monthlyInstalment") is not None else price["monthly"]),
        "instalment": kwacha(application.get("monthlyInstalment") if application.get("monthlyInstalment") is not None else price["monthly"]), "net_disbursed": kwacha(amount), **terms_values(application.get("terms"), tenure), **schedule_values(amount, tenure, product, application, at),
        "conditions": obj(approval).get("conditions") or "None.", "offer_expiry_date": long_date(application["offerExpiresAt"]) if application.get("offerExpiresAt") else "the date we tell you", "decision_date": long_date(application.get("decidedAt")), "approved_by": obj(approval).get("officerName") or "", "lender_name": lender, "today": long_date(at)}


def merge_values_for(application):
    approval = application_row(fetch_one("SELECT * FROM appraisals WHERE application_id=%s AND verdict='approve' ORDER BY created_at DESC LIMIT 1", [application["id"]]))
    return merge_values_data(application, approval=approval, product=product_for(application, build_products(get_setting("products"))), catalog=build_collateral_catalog(get_setting("collateral")), lender=lender_name(), at=now())


def offer_documents_of(application_id):
    rows = [application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s AND source='system' ORDER BY created_at DESC", [application_id])]
    latest = {}
    for row in rows:
        if not (row.get("slot") or "").startswith("offer.") or not obj(row.get("meta")).get("kind"):
            continue
        meta = row["meta"]
        latest.setdefault(meta["kind"], {}).setdefault("signed" if meta.get("signed") else "unsigned", row)
    return latest


def insert_document(application, *, slot, kind, label, filename, rendered, meta):
    content = rendered["bytes"]
    stored = put_blob(f"applications/{application['id']}/{slot}-{filename}", content, contentType="application/pdf")
    return application_row(fetch_one("""INSERT INTO application_documents(application_id,slot,doc_type,label,pathname,url,filename,content_type,size,source,meta)
        VALUES (%s,%s,%s,%s,%s,%s,%s,'application/pdf',%s,'system',%s::jsonb) RETURNING *""", [application["id"], slot, kind, label, stored["pathname"], stored["url"], filename, len(content), dumps({**meta, "sha256": hashlib.sha256(content).hexdigest(), "signatureSpots": rendered["signatureSpots"]})]))


def ensure_offer_documents(application_id):
    # Shared database advisory lock replaces Node's process-local inFlight map.
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ["los:offer-documents:" + application_id])
        application = find_application(application_id)
        if not application or application["status"] not in ("approved", "accepted", "disbursed"):
            return {}
        existing = offer_documents_of(application_id)
        if existing.get("offer_letter", {}).get("unsigned"):
            return existing
        values = merge_values_for(application)
        try:
            template = published("offer_letter")
            rendered = render_template(template, values)
            label = vocabulary()["kinds"]["offer_letter"]["label"]
            filename = label.replace(" ", "-").lower() + "-" + application["reference"] + ".pdf"
            insert_document(application, slot="offer.offer_letter", kind="offer_letter", label=label, filename=filename, rendered=rendered, meta={"kind": "offer_letter", "templateVersion": template["version"], "templateSource": template["source"], "signed": False})
        except Exception as error:
            log.warning("[offer documents] offer_letter for %s not made", application["reference"])
            add_event(application_id=application_id, type="document", message=f"The offer letter could not be generated: {error}")
        return offer_documents_of(application_id)
