from __future__ import annotations

import smtplib
from email.message import EmailMessage
from html import escape
from pathlib import Path
from string import Template

from .models import Recipient, record_event


PACKAGE_DIR = Path(__file__).resolve().parent
EMAIL_TEMPLATE_DIR = PACKAGE_DIR / "email_templates"


def resolve_template_path(template_name: str) -> Path:
    """Resolve a template name to a path *inside* EMAIL_TEMPLATE_DIR only.

    SECURITY: ``template_name`` originates from operator input
    (``create-campaign --template ...``) and is later read from disk during a
    send. Without this guard, ``../../../../etc/passwd`` or an absolute path
    would let a campaign row exfiltrate arbitrary files into an outbound email.
    We reject any separators up front, then re-check with a resolved-prefix
    comparison as defense in depth (symlinks, ``..`` survivors).
    """
    name = (template_name or "").strip()
    if not name or name != Path(name).name or name.startswith("."):
        raise ValueError(f"Invalid template name '{template_name}' (must be a bare .html filename)")
    candidate = (EMAIL_TEMPLATE_DIR / name).resolve()
    if candidate.parent != EMAIL_TEMPLATE_DIR.resolve():
        raise ValueError(f"Template '{template_name}' escapes the template directory")
    if not candidate.is_file():
        raise FileNotFoundError(f"Email template '{name}' was not found")
    return candidate


def available_templates() -> list[str]:
    return sorted(p.name for p in EMAIL_TEMPLATE_DIR.glob("*.html"))


def render_email(template_name: str, recipient: Recipient, base_url: str) -> str:
    template_path = resolve_template_path(template_name)
    template = Template(template_path.read_text(encoding="utf-8"))
    # Escape the display name: it can arrive from a CSV import and is injected
    # into email HTML. Escaping keeps a stray "<b>" or quote from becoming markup
    # in a recipient's inbox. Tokens are hex from uuid4, so links need no escaping.
    return template.safe_substitute(
        display_name=escape(recipient.display_name),
        tracking_pixel=f"{base_url}/t/{recipient.token}.gif",
        training_link=f"{base_url}/c/{recipient.token}",
    )


def build_message(sender: str, recipient: Recipient, subject: str, html: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient.email
    message["Subject"] = subject
    # A visible header so nobody who inspects the raw message mistakes a training
    # simulation for a real attack — honesty is part of keeping this defensive.
    message["X-Phish-Pond"] = "authorized-awareness-simulation"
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
    starttls: bool = True,
    dry_run: bool = True,
) -> str:
    """Render (dry-run) or deliver one message.

    OPERATOR SAFETY: a real send only happens when the CLI passes
    ``dry_run=False`` behind its ``--authorized-training`` gate. This function
    never records a 'sent' event for a dry run, so metrics reflect real delivery.
    """
    message = build_message(sender, recipient, subject, html)
    if dry_run:
        # Dry-run is the default because surprises belong in birthday cards, not
        # mail servers.
        return message.as_string()

    with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as smtp:
        if starttls:
            # Upgrade to TLS when the relay supports it. Local test servers
            # (python -m smtpd DebuggingServer) do not, so surface a clear,
            # actionable message instead of a bare SMTPNotSupportedError.
            try:
                smtp.starttls()
            except smtplib.SMTPNotSupportedError as exc:
                raise RuntimeError(
                    f"{smtp_host}:{smtp_port} does not offer STARTTLS. "
                    "Use a TLS-capable relay, or pass --no-starttls for a trusted local test server."
                ) from exc
        if smtp_user and smtp_password:
            smtp.login(smtp_user, smtp_password)
        smtp.send_message(message)
    record_event(db_path, recipient.token, "sent")
    return f"sent:{recipient.email}"
