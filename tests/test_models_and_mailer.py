from __future__ import annotations

from pathlib import Path

from phish_pond.mailer import render_email, send_message
from phish_pond.models import add_recipient, campaign_stats, create_campaign, get_campaign, record_event


def test_campaign_recipient_and_events_are_tracked(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "Quarterly Training", "Security check", "invoice_nudge.html")
    recipient = add_recipient(db, campaign.id, "alex@example.com", "Alex")

    assert record_event(db, recipient.token, "opened", "pytest", "127.0.0.1") is True
    assert record_event(db, recipient.token, "clicked", "pytest", "127.0.0.1") is True

    stats = campaign_stats(db)
    assert stats[0]["recipients"] == 1
    assert stats[0]["opened"] == 1
    assert stats[0]["clicked"] == 1


def test_unknown_tracking_token_is_ignored(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"

    assert record_event(db, "missing", "opened") is False


def test_email_rendering_includes_training_links(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "Quarterly Training", "Security check", "invoice_nudge.html")
    recipient = add_recipient(db, campaign.id, "alex@example.com", "Alex")

    html = render_email("invoice_nudge.html", recipient, "http://training.local")

    assert "Alex" in html
    assert f"http://training.local/c/{recipient.token}" in html
    assert f"http://training.local/t/{recipient.token}.gif" in html


def test_get_campaign_returns_configured_subject_and_template(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "Quarterly Training", "Read this, kindly", "invoice_nudge.html")

    loaded = get_campaign(db, campaign.id)

    assert loaded.subject == "Read this, kindly"
    assert loaded.template == "invoice_nudge.html"


def test_dry_run_send_does_not_record_sent_event(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "Quarterly Training", "Security check", "invoice_nudge.html")
    recipient = add_recipient(db, campaign.id, "alex@example.com", "Alex")
    html = render_email("invoice_nudge.html", recipient, "http://training.local")

    message = send_message(
        db_path=str(db),
        smtp_host="localhost",
        smtp_port=1025,
        sender="training@example.com",
        recipient=recipient,
        subject="Security check",
        html=html,
        dry_run=True,
    )

    assert "To: alex@example.com" in message
    assert campaign_stats(db)[0]["sent"] == 0
