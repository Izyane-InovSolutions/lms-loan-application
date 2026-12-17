"""Emails over SMTP with Node's subjects, texts and layout (api/_lib/email.js).

The transport is Django's SMTP backend configured from Node's variables (settings: EMAIL_HOST,
EMAIL_PORT, EMAIL_USE_TLS/SSL, EMAIL_HOST_USER/PASSWORD, DEFAULT_FROM_EMAIL). A failure raises,
as nodemailer's sendMail rejects; callers decide what that means.
"""

from __future__ import annotations

from email.mime.image import MIMEImage

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

from .branding import brand_name
from .email_layout import code_block, details, item_list, notice, paragraph, render_email


def _from_email() -> str | None:
    """DEFAULT_FROM_EMAIL, else EMAIL_HOST_USER (los/settings.py), as email.js."""
    return settings.DEFAULT_FROM_EMAIL or None


def send(*, to: str, subject: str, text: str, attachments=(), **layout) -> None:
    """One message: the plain text, and the branded HTML with its inline logo."""
    # Node: renderEmail({ title: subject, ...layout }), so the layout's own title wins.
    title = layout.pop("title_override", subject)
    rendered = render_email(title=title, **layout)
    message = EmailMultiAlternatives(subject=subject, body=text, from_email=_from_email(), to=[to], connection=get_connection(fail_silently=False))
    message.attach_alternative(rendered["html"], "text/html")
    for attachment in [*attachments, *rendered["attachments"]]:
        if attachment.get("cid"):
            subtype = attachment["contentType"].split("/", 1)[1]
            part = MIMEImage(attachment["content"], _subtype=subtype)
            part.add_header("Content-ID", f"<{attachment['cid']}>")
            part.add_header("Content-Disposition", "inline", filename=attachment["filename"])
            message.attach(part)
        else:
            message.attach(attachment["filename"], attachment["content"], attachment.get("contentType"))
    message.send(fail_silently=False)


DO_NOT_SHARE = "If you didn’t ask for this code, ignore this email and don’t share the code with anyone. We will never ask you for it by phone."


def send_stage_documents_email(address, *, reference, documents, url, attachments=()):
    to_sign = any(document["sign"] for document in documents)
    subject = f"Documents to sign for {reference}" if to_sign else f"Documents for {reference}"
    lead = "We have attached documents for your loan application. Please read them, then sign online, or print, sign and upload a scan or photo of each one marked to sign." if to_sign else "We have attached documents for your loan application. Please read them and keep them for your records."
    lines = [document["label"] + (" (to sign)" if document["sign"] else "") for document in documents]
    action = "Sign your documents" if to_sign else "See your application"
    send(to=address, subject=subject, text=lead + "\n\n" + "\n".join("- " + line for line in lines) + f"\n\n{action}: {url}\n\nReference: {reference}",
        preheader=f"{len(documents)} {'document' if len(documents) == 1 else 'documents'} ready for your signature" if to_sign else "Your loan documents", eyebrow="Action needed" if to_sign else "Your documents",
        title_override="Your documents are ready to sign" if to_sign else "Your loan documents", blocks=[paragraph(lead), item_list([{"label": document["label"], "badge": "To sign" if document["sign"] else "To keep"} for document in documents]), details([["Reference", reference], ["Attached", f"{len(attachments)} PDF{'s' if len(attachments) != 1 else ''}"]])],
        action={"label": action, "url": url}, footnote="Signing online takes a minute: you draw or type your signature and confirm it with a code we email you.", attachments=attachments)


def send_application_update_email(address, *, reference, headline, body, url):
    send(to=address, subject=f"{headline} — application {reference}", text=f"{body}\n\nSee your application: {url}\n\nReference: {reference}", preheader=body, eyebrow="Application update", title_override=headline,
        blocks=[paragraph(body), details([["Reference", reference]])], action={"label": "See your application", "url": url}, footnote="For your security, the details are only shown once you sign in.")


def send_otp_email(address: str, code: str, *, purpose: str = "resume", agent_name: str = "") -> None:
    if purpose == "start":
        return send(
            to=address,
            subject="Your code to start your loan application",
            text=f"Your code to start your loan application is {code}. It expires in 10 minutes. If you did not start an application, someone may be trying to use your email: do not share this code.",
            preheader=f"{code} is your verification code",
            eyebrow="Verification code",
            title_override="Confirm it’s you",
            blocks=[paragraph("Enter this code on the application form to confirm this is your email address."), code_block(code), notice(DO_NOT_SHARE, tone="warning")],
        )
    if purpose == "sign":
        return send(
            to=address,
            subject="Your code to sign your loan documents",
            text=f"Your code to sign your loan documents is {code}. It expires in 10 minutes. If you did not ask for it, do not share it with anyone.",
            preheader=f"{code} is your signing code",
            eyebrow="Signing code",
            title_override="Confirm your signature",
            blocks=[paragraph("Enter this code on the signing page to confirm it’s you signing your loan documents."), code_block(code), notice(DO_NOT_SHARE, tone="warning")],
        )
    if purpose == "offer":
        who = agent_name or "our staff member"
        return send(
            to=address,
            subject="Accept your loan offer",
            text=f"To accept your loan offer with {who}, read them this code: {code}. It expires in 10 minutes. You can also accept it yourself at any time by signing in to your applications.",
            preheader=f"Read {code} to {who} to accept your offer",
            eyebrow="Accepting in person",
            title_override="Accept your loan offer",
            blocks=[paragraph(f"To accept your loan offer with {who}, read them this code."), code_block(code), paragraph("You can also accept it yourself at any time by signing in to your applications.", muted=True)],
        )
    if purpose == "consent":
        brand = brand_name()
        who = f"{agent_name}, a {brand} agent," if agent_name else f"A {brand} agent"
        return send(
            to=address,
            subject="Confirm your loan application",
            text=f"{who} is completing a loan application with you. If you agree to it being submitted, read this code to them: {code}. It expires in 10 minutes. If you are not applying for a loan, do not share it.",
            preheader="Read this code to your agent to submit your application",
            eyebrow="Your consent",
            title_override="Confirm your loan application",
            blocks=[
                paragraph(f"{who} is completing a loan application with you. If you agree to it being submitted, read this code to them."),
                code_block(code),
                notice("If you are not applying for a loan, don’t share this code with anyone.", tone="warning"),
            ],
        )
    if purpose == "login":
        return send(
            to=address,
            subject="Your code to sign in to your applications",
            text=f"Your code to sign in to your loan applications is {code}. It expires in 10 minutes. If you did not ask for it, do not share it with anyone.",
            preheader=f"{code} is your sign-in code",
            eyebrow="Sign-in code",
            title_override="Sign in to your applications",
            blocks=[paragraph("Enter this code to sign in and see your loan applications."), code_block(code), notice(DO_NOT_SHARE, tone="warning")],
        )
    return send(
        to=address,
        subject="Your loan application resume code",
        text=f"Your verification code is {code}. It expires in 10 minutes.",
        preheader=f"{code} is your code to continue your application",
        eyebrow="Verification code",
        title_override="Continue your application",
        blocks=[paragraph("Enter this code to pick up your loan application where you left off."), code_block(code), notice(DO_NOT_SHARE, tone="warning")],
    )


def send_password_link_email(address: str, *, name, url: str, purpose: str, invited_by=None, role_label=None) -> None:
    """Staff account links: 'invite' (7 days) or 'reset' (1 hour)."""
    is_invite = purpose == "invite"
    subject = "You’ve been invited to the loan workspace" if is_invite else "Reset your loan workspace password"
    intro = (
        f"{invited_by or 'An administrator'} has invited you to the loan workspace as {role_label}."
        if is_invite
        else "We received a request to reset your password. If it wasn’t you, you can ignore this email."
    )
    action = "Set your password" if is_invite else "Choose a new password"
    expiry = "This link expires in 7 days." if is_invite else "This link expires in 1 hour."
    send(
        to=address,
        subject=subject,
        text=f"Hello {name},\n\n{intro}\n\n{action}: {url}\n\n{expiry}",
        preheader=intro,
        eyebrow="Invitation" if is_invite else "Password reset",
        title_override=f"Welcome, {name}" if is_invite else "Reset your password",
        blocks=[paragraph(f"Hello {name},"), paragraph(intro), *([details([["Your role", role_label or "Staff"]])] if is_invite else [])],
        action={"label": action, "url": url},
        footnote=expiry,
    )


__all__ = ["details", "item_list", "send", "send_otp_email", "send_password_link_email"]
