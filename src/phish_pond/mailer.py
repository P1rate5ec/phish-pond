from __future__ import annotations

import smtplib
from email.message import EmailMessage
from pathlib import Path
from string import Template

from .models import Recipient, record_event


PACKAGE_DIR = Path(__file__).resolve().parent
EMAIL_TEMPLATE_DIR = PACKAGE_DIR / "email_templates"


def render_email(template_name: str, recipient: Recipient, base_url: str) -> str:
    template_path = EMAIL_TEMPLATE_DIR / template_name
    if not template_path.exists():
        raise FileNotFoundError(f"Email template {template_name} was not found")
    template = Template(template_path.read_text(encoding="utf-8"))
    return template.safe_substitute(
        display_name=recipient.display_name,
        tracking_pixel=f"{base_url}/t/{recipient.token}.gif",
        training_link=f"{base_url}/c/{recipient.token}",
    )


def build_message(sender: str, recipient: Recipient, subject: str, html: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient.email
    message["Subject"] = subject
    message.set_content("This awareness-training message requires an HTML-capable email client.")
    message.add_alternative(html, subtype="html")
    return message


def send_message(
    *,
    db_path: str,
    smtp_host: str,
    smtp_port: int,
    sender: str,
    recipient: Recipient,
    subject: str,
    html: str,
    smtp_user: str | None = None,
    smtp_password: str | None = None,
    dry_run: bool = True,
) -> str:
    message = build_message(sender, recipient, subject, html)
    if dry_run:
        # Dry-run is the default because surprises belong in birthday cards, not mail servers.
        return message.as_string()

    with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as smtp:
        smtp.starttls()
        if smtp_user and smtp_password:
            smtp.login(smtp_user, smtp_password)
        smtp.send_message(message)
    record_event(db_path, recipient.token, "sent")
    return f"sent:{recipient.email}"

