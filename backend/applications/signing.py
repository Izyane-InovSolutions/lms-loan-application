"""Immutable signed PDF copies and the compatible HMAC signature record."""
import base64
import hashlib
import re
import uuid
from zoneinfo import ZoneInfo

from configuration.blob import delete_blobs, put_blob, read_blob
from configuration.pdf import sign_pdf
from core.http import fail
from core.json import dumps
from core.security._js import iso_string, js_string, js_truthy
from core.security.client_ip import client_ip, header
from core.security.seal import seal_of
from staff.db import execute, fetch_all, fetch_one, is_uuid, now
from staff.inputs import js_slice, text
from .offer_documents import ensure_offer_documents, long_date
from .products import obj
from .records import application_row


def parse_signature(input):
    input = obj(input)
    name = text(input.get("name"), 100)
    if len(name.encode("utf-16-le")) // 2 < 3:
        fail(400, "Type your full name as your signature.", "signature_required")
    method = "typed" if input.get("method") == "typed" else "drawn"
    match = re.fullmatch(r"data:image/png;base64,([A-Za-z0-9+/=]+)", js_string(input.get("image") or ""))
    if not match:
        fail(400, "Sign in the box first.", "signature_required")
    # Buffer.from(base64) accepts missing padding and stops at the first '='.
    raw = match[1].split("=", 1)[0]
    raw = raw[:len(raw) - 1] if len(raw) % 4 == 1 else raw
    png = base64.b64decode(raw + "=" * (-len(raw) % 4))
    if len(png) > 300 * 1024 or png[:4] != b"\x89PNG":
        fail(400, "That signature could not be read. Clear it and sign again.", "invalid_signature")
    return {"name": name, "method": method, "png": png, "dataUrl": "data:image/png;base64," + match[1]}


def sign_documents(*, application, documents, signature, request, captured_by=None, code_verified=True, confirmed_by="code", reissue):
    id, signed_at = str(uuid.uuid4()), now()
    ip, agent = client_ip(request), js_slice(js_string(header(request, "user-agent") or ""), 300)
    recorded = []
    for document in documents:
        kind, label, original, slot = (document[key] for key in ("kind", "label", "original", "slot"))
        stored = read_blob(original)
        if not stored:
            fail(410, f"The {label.lower()} is missing from storage. {reissue}", "gone")
        before = hashlib.sha256(stored["data"]).hexdigest()
        meta = obj(original.get("meta"))
        if meta.get("sha256") and meta["sha256"] != before:
            fail(409, f"The {label.lower()} has changed since it was issued. {reissue}", "document_changed")
        local = signed_at.astimezone(ZoneInfo("Africa/Lusaka"))
        signed_time = long_date(signed_at) + f" at {local:%H:%M:%S} (Lusaka), " + iso_string(signed_at)
        confirmation = "Not confirmed by code" if not code_verified else f"Signed in to their account with a one-time code emailed to {application['applicantEmail']}" if confirmed_by == "sign_in" else f"A one-time code emailed to {application['applicantEmail']}"
        rows = [["Document", f"{label}, {application['reference']}"], ["Signed by", signature["name"]], ["Email", application["applicantEmail"]], ["Signed at", signed_time], ["How", "Typed their name as their signature" if signature["method"] == "typed" else "Drew their signature on screen"], ["Confirmed with", confirmation],
            *([["In person with", f"{captured_by['name']} (staff)"]] if captured_by else []), ["IP address", ip or "unknown"], ["Device", agent or "unknown"], ["Fingerprint before signing (SHA-256)", before], ["Template version", js_string(meta["templateVersion"]) if meta.get("templateVersion") is not None else ""], ["Signature record", id]]
        statement = f"{signature['name']} signed this {label.lower()} electronically, " + ("signed in to their account with a one-time code sent to their email address" if confirmed_by == "sign_in" else "after confirming a one-time code sent to their email address") + ". The fingerprint below identifies the exact document they were shown: any change to that document gives a different fingerprint."
        content = sign_pdf(stored["data"], signature=signature["png"], signature_spots=meta.get("signatureSpots") or [], signed_on=long_date(signed_at), record={"signerName": signature["name"], "statement": statement, "rows": rows})
        after = hashlib.sha256(content).hexdigest()
        filename = re.sub(r"\.pdf$", "-signed.pdf", original["filename"], flags=re.I)
        put = put_blob(f"applications/{application['id']}/{slot}-signed-{filename}", content, contentType="application/pdf")
        signed_meta = {"kind": kind, "signed": True, "sha256": after, "signedFrom": original["id"], "signatureId": id, "templateVersion": meta.get("templateVersion")}
        row = fetch_one("INSERT INTO application_documents(application_id,slot,doc_type,label,pathname,url,filename,content_type,size,source,meta) VALUES (%s,%s,%s,%s,%s,%s,%s,'application/pdf',%s,'system',%s::jsonb) RETURNING id", [application["id"], slot + ".signed", kind + "_signed", label + " (signed)", put["pathname"], put["url"], filename, len(content), dumps(signed_meta)])
        recorded.append({"kind": kind, "label": label, "documentId": original["id"], "sha256": before, "signedDocumentId": row["id"], "signedSha256": after, "templateVersion": meta.get("templateVersion")})
    record = {"id": id, "applicationId": application["id"], "signerName": signature["name"], "signerEmail": application["applicantEmail"], "method": signature["method"], "image": signature["dataUrl"], "codeVerified": code_verified, "capturedBy": obj(captured_by).get("id"), "ip": ip, "userAgent": agent, "documents": recorded, "signedAt": signed_at}
    sealed = seal_of(record)
    return application_row(fetch_one("INSERT INTO signatures(id,application_id,signer_name,signer_email,method,image,code_verified,captured_by,ip,user_agent,documents,signed_at,seal) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *", [id, application["id"], signature["name"], application["applicantEmail"], signature["method"], signature["dataUrl"], code_verified, obj(captured_by).get("id"), ip, agent, dumps(recorded), signed_at, sealed]))


def sign_offer_documents(*, application, signature, request, captured_by=None, code_verified=True, confirmed_by="code"):
    docs = ensure_offer_documents(application["id"])
    if not obj(docs.get("offer_letter")).get("unsigned"):
        fail(503, "Your offer documents aren’t ready yet. Please try again in a minute.", "documents_not_ready")
    return sign_documents(application=application, documents=[{"kind": "offer_letter", "label": "Offer letter", "original": docs["offer_letter"]["unsigned"], "slot": "offer.offer_letter"}], signature=signature, request=request, captured_by=captured_by, code_verified=code_verified, confirmed_by=confirmed_by, reissue="Ask us to reissue your offer.")


def sign_stage_document(*, application, original, signature, request):
    return sign_documents(application=application, documents=[{"kind": original["meta"]["kind"], "label": original["label"], "original": original, "slot": original["slot"]}], signature=signature, request=request, confirmed_by="sign_in", reissue="Ask us to send it again.")


def discard_signature(signature):
    if not signature:
        return
    ids = [entry["signedDocumentId"] for entry in signature.get("documents") or [] if entry.get("signedDocumentId")]
    if ids:
        rows = [application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s AND id=ANY(%s::uuid[])", [signature["applicationId"], ids])]
        try:
            delete_blobs(rows)
        except Exception:
            pass
        execute("DELETE FROM application_documents WHERE id=ANY(%s::uuid[])", [ids])
    execute("DELETE FROM signatures WHERE id=%s", [signature["id"]])
