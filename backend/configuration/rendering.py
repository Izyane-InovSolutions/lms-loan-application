"""Rendering a stored document template (api/_lib/offerDocuments.js renderTemplate)."""
import os

from accounts.branding import letterhead_logo
from accounts.theme import FONT_OPTIONS
from core.security._js import js_truthy
from .branding import brand_name, get_branding
from .blob import read_blob
from .pdf import fill_uploaded_pdf, render_text_template


def lender_name():
    return os.environ.get("LENDER_NAME", "").strip() or brand_name()


def letterhead(name=None):
    branding = get_branding()
    return {"name": name or branding["name"], "logo": letterhead_logo(branding), "address": branding["address"],
            "contacts": "   ·   ".join(branding[key] for key in ("phone", "email", "website") if js_truthy(branding.get(key))),
            "colour": branding["colour"], "serif": FONT_OPTIONS.get(branding["font"], {}).get("pdf") == "serif"}


def render_template(template, values, *, label=None, signature=True):
    label = label or template["title"]
    footer = f'{values["lender_name"]}   ·   {values["reference"]}'
    if template["source"] == "pdf":
        stored = read_blob({"pathname": template["pdfPathname"], "url": template["pdfUrl"]})
        if not stored:
            raise ValueError(f"The uploaded {label.lower()} is no longer in storage. Upload it again.")
        rows = [["Borrower", ", ".join(values[key] for key in ("customer_name", "company_name") if js_truthy(values.get(key)))],
                ["NRC", values.get("customer_nrc")], ["Amount", values.get("amount")], ["Tenure", values.get("tenure")]]
        if js_truthy(values.get("interest_rate")):
            rows.extend([[label, values.get(key)] for label, key in (("Interest rate", "interest_rate"), ("Calculation", "calculation_method"), ("Repayment frequency", "repayment_frequency"),
                        ("Instalment", "instalment"), ("Number of instalments", "number_of_instalments"), ("Charges (total)", "total_charges"), ("Net amount paid out", "net_disbursed"), ("Total repayable", "total_repayable"))])
        else:
            rows.extend([["Interest", f'{values.get("interest", "undefined")} ({values.get("interest_amount", "undefined")})'],
                         ["Facility fee", values.get("facility_fee")], ["Total repayable", values.get("total_repayable")], ["Monthly instalment", values.get("monthly_instalment")]])
        rows.extend([["Conditions", values.get("conditions")], ["Offer open until", values.get("offer_expiry_date")]])
        return fill_uploaded_pdf(stored["data"], values=values, footer=footer,
                                 summary={"title": label + ": summary", "intro": f'The terms of the loan offered under application {values["reference"]}.', "rows": rows})
    return render_text_template(title=template["title"], body=template["body"], values=values, footer=footer, signature=signature, letterhead=letterhead(values["lender_name"]), producer=brand_name() + " workspace")
