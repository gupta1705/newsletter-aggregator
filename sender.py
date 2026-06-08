"""
Layer 5 - Email Sender
Sends the HTML digest to all recipients.

Provider selection:
  - RESEND_API_KEY present: send through Resend Batch API (up to 100/request)
  - SMTP_HOST present: send through any SMTP provider (single send via BCC)
  - EMAIL_PROVIDER=gmail: optional legacy Gmail SMTP mode (single send via BCC)
  - otherwise: write an .eml preview file to outbox/ without sending

Fixes applied (2026-06-04):
  Fix 1 - Resend Batch API:  Replaced per-recipient HTTP loop with a single
                             POST to /emails/batch (up to 100 per request).
  Fix 2 - SMTP BCC:          Single SMTP send; sender in To, all subscribers
                             in Bcc so recipients cannot see each other.
  Fix 3 - Unsubscribe footer: Anti-spam compliant footer injected into every
                             outgoing HTML body before delivery.
  Fix 4 - Outbox path:       Anchored to _SCRIPT_DIR / "outbox" so scheduled
                             runs from any working directory still work.
"""

import os
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import requests

_SCRIPT_DIR = Path(__file__).parent.resolve()


def _from_address():
    return os.environ.get("NEWSLETTER_FROM") or os.environ.get("GMAIL_USER")


def _from_name():
    return os.environ.get("NEWSLETTER_FROM_NAME") or "Newsletter Curator"


def _int_env(name, default):
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


# Fix 3: unsubscribe footer template — injected before </body> in every send
_UNSUBSCRIBE_FOOTER = """
<div style="margin:32px auto;max-width:620px;text-align:center;
            font-family:'Segoe UI',Arial,Helvetica,sans-serif">
  <p style="margin:0;font-size:11px;color:#aaa;line-height:1.6">
    You are receiving this because you subscribed to the Newsletter Digest.<br>
    To unsubscribe, reply with &ldquo;Unsubscribe&rdquo; in the subject line or email
    <a href="mailto:{from_addr}?subject=Unsubscribe"
       style="color:#aaa;text-decoration:underline">{from_addr}</a>.
  </p>
</div>
"""


def _inject_footer(html_body, from_addr):
    """Fix 3: Append the unsubscribe footer just before </body>."""
    footer = _UNSUBSCRIBE_FOOTER.format(from_addr=from_addr)
    if "</body>" in html_body:
        return html_body.replace("</body>", footer + "</body>", 1)
    return html_body + footer


def _message(subject, html_body, to_addr, sender_email):
    """Build a MIME message. BCC routing is handled entirely by the smtp.sendmail() envelope."""
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"{_from_name()} <{sender_email}>"
    msg["To"] = to_addr
    # No Bcc header is set here — subscriber addresses stay out of message headers.
    # Hidden delivery is done by passing all_recipients into smtp.sendmail() directly.

    plain_text = (
        f"{subject}\n\n"
        "This email is best viewed in an HTML-capable email client.\n"
        "If you cannot see the content, please enable HTML email viewing.\n\n"
        "To unsubscribe, reply with 'Unsubscribe' in the subject line."
    )
    msg.attach(MIMEText(plain_text, "plain"))
    msg.attach(MIMEText(html_body, "html"))
    return msg


def _provider():
    configured = os.environ.get("EMAIL_PROVIDER", "").strip().lower()
    if configured:
        return configured
    if os.environ.get("RESEND_API_KEY"):
        return "resend"
    if os.environ.get("SMTP_HOST"):
        return "smtp"
    return "file"


def _send_resend(subject, html_body, recipients):
    """Fix 1: Use Resend Batch API — up to 100 emails per HTTP request."""
    api_key = os.environ.get("RESEND_API_KEY")
    sender_email = _from_address()
    if not api_key:
        raise ValueError("RESEND_API_KEY must be set for EMAIL_PROVIDER=resend")
    if not sender_email:
        raise ValueError("NEWSLETTER_FROM must be set for EMAIL_PROVIDER=resend")

    # Fix 3: inject unsubscribe footer before delivery
    body_with_footer = _inject_footer(html_body, sender_email)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    from_field = f"{_from_name()} <{sender_email}>"
    BATCH_SIZE = 100

    for batch_start in range(0, len(recipients), BATCH_SIZE):
        batch = recipients[batch_start: batch_start + BATCH_SIZE]
        # Resend batch endpoint accepts a list of message objects
        payload = [
            {
                "from": from_field,
                "to": [recipient],
                "subject": subject,
                "html": body_with_footer,
            }
            for recipient in batch
        ]
        response = requests.post(
            "https://api.resend.com/emails/batch",
            headers=headers,
            json=payload,
            timeout=60,
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"Resend Batch API error {response.status_code}: {response.text[:500]}"
            )
        print(f"  Resend batch sent: {len(batch)} recipients")

    print(f"Email sent through Resend Batch API to {len(recipients)} recipients")
    return True


def _send_smtp(subject, html_body, recipients, gmail=False):
    """Fix 2: Single SMTP send — sender in To, all subscribers in Bcc."""
    host = "smtp.gmail.com" if gmail else os.environ.get("SMTP_HOST")
    port = _int_env("SMTP_PORT", 465 if gmail else 587)
    username = os.environ.get("GMAIL_USER" if gmail else "SMTP_USER")
    password = os.environ.get("GMAIL_APP_PASSWORD" if gmail else "SMTP_PASSWORD")
    sender_email = _from_address() or username
    use_ssl = os.environ.get("SMTP_USE_SSL", "true" if gmail else "false").lower() == "true"
    use_starttls = os.environ.get("SMTP_STARTTLS", "false" if use_ssl else "true").lower() == "true"

    if not host or not sender_email:
        raise ValueError("SMTP_HOST and NEWSLETTER_FROM/SMTP_USER must be set for SMTP sending")
    if gmail and (not username or not password):
        raise ValueError("GMAIL_USER and GMAIL_APP_PASSWORD must be set for EMAIL_PROVIDER=gmail")

    # Fix 3: inject unsubscribe footer before delivery
    body_with_footer = _inject_footer(html_body, sender_email)

    # Fix 2: sender goes in To; subscribers go in Bcc — single SMTP transaction
    msg = _message(subject, body_with_footer, sender_email, sender_email)
    all_recipients = [sender_email] + list(recipients)

    smtp_cls = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
    with smtp_cls(host, port) as smtp:
        if use_starttls:
            smtp.starttls()
        if username and password:
            smtp.login(username, password)
        smtp.sendmail(sender_email, all_recipients, msg.as_string())

    print(f"Email sent through {'Gmail' if gmail else 'SMTP'} to {len(recipients)} recipients (via BCC)")
    return True


def _write_preview(subject, html_body, recipients):
    sender_email = _from_address() or "newsletter@example.com"
    # Fix 4: anchor outbox to script directory — safe for cron/CI environments
    outbox_dir = _SCRIPT_DIR / "outbox"
    outbox_dir.mkdir(exist_ok=True)
    filename = f"newsletter-{datetime.now().strftime('%Y-%m-%d-%H%M%S')}.eml"
    outbox_path = outbox_dir / filename

    # Fix 3: inject footer; Fix 2: sender in To, subscribers in Bcc for preview
    body_with_footer = _inject_footer(html_body, sender_email)
    msg = _message(subject, body_with_footer, sender_email, sender_email)
    outbox_path.write_text(msg.as_string(), encoding="utf-8")
    print(f"No email provider configured. Preview email written to {outbox_path}")
    return False


def send(subject, html_body, recipients):
    """
    Send the HTML digest email to all recipients.

    Returns True when a provider actually sent the email, False for preview-only
    file output.
    """
    if not recipients:
        raise ValueError("At least one recipient is required")

    provider = _provider()
    print(f"Delivery provider: {provider}")

    if provider == "resend":
        return _send_resend(subject, html_body, recipients)
    if provider == "smtp":
        return _send_smtp(subject, html_body, recipients)
    if provider == "gmail":
        return _send_smtp(subject, html_body, recipients, gmail=True)
    if provider in {"file", "preview", "dry-run", "dryrun"}:
        return _write_preview(subject, html_body, recipients)

    raise ValueError(
        "EMAIL_PROVIDER must be one of: resend, smtp, gmail, file"
    )
