from __future__ import annotations

import json
from pathlib import Path

import pytest

from phish_pond.cli import main
from phish_pond.mailer import render_email, resolve_template_path, send_message
from phish_pond.models import (
    ValidationError,
    add_recipient,
    campaign_stats,
    create_campaign,
    get_campaign,
    import_recipients,
    record_event,
    recipient_report,
    validate_email,
)


# --------------------------------------------------------------------------- #
# Original behaviour (regression guard)
# --------------------------------------------------------------------------- #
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


# --------------------------------------------------------------------------- #
# Correctness: distinct-recipient counting
# --------------------------------------------------------------------------- #
def test_repeated_opens_count_one_recipient(tmp_path: Path) -> None:
    # A pixel fetched many times is still one person; open rate must stay <= 100%.
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "C", "S", "invoice_nudge.html")
    recipient = add_recipient(db, campaign.id, "a@example.com", "A")
    for _ in range(5):
        record_event(db, recipient.token, "opened")
    stats = campaign_stats(db)[0]
    assert stats["recipients"] == 1
    assert stats["opened"] == 1  # not 5


# --------------------------------------------------------------------------- #
# Security: input validation & path traversal
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("bad", ["notanemail", "a b@x.com", "a@b", "x@example.com\nBcc: evil@x.com", ""])
def test_validate_email_rejects_bad_input(bad: str) -> None:
    with pytest.raises(ValidationError):
        validate_email(bad)


def test_add_recipient_rejects_bad_email(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "C", "S", "invoice_nudge.html")
    with pytest.raises(ValidationError):
        add_recipient(db, campaign.id, "nope", "Name")


def test_add_recipient_unknown_campaign_is_clean_error(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    with pytest.raises(ValueError, match="Campaign #999"):
        add_recipient(db, 999, "a@example.com", "A")


@pytest.mark.parametrize("bad", ["../secret.txt", "../../etc/passwd", "sub/dir.html", "/abs.html", ".hidden"])
def test_template_path_traversal_is_blocked(bad: str) -> None:
    with pytest.raises(ValueError):
        resolve_template_path(bad)


def test_display_name_is_html_escaped(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "C", "S", "invoice_nudge.html")
    recipient = add_recipient(db, campaign.id, "a@example.com", "<b>Bob</b>")
    html = render_email("invoice_nudge.html", recipient, "http://t.local")
    assert "<b>Bob</b>" not in html
    assert "&lt;b&gt;Bob&lt;/b&gt;" in html


# --------------------------------------------------------------------------- #
# CSV import
# --------------------------------------------------------------------------- #
def test_import_recipients_adds_valid_skips_invalid(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "C", "S", "invoice_nudge.html")
    csv_file = tmp_path / "roster.csv"
    csv_file.write_text(
        "email,name\n"
        "good@example.com,Good Person\n"
        "bad-address,Broken\n"
        "second@example.com,Second\n",
        encoding="utf-8",
    )
    summary = import_recipients(db, campaign.id, csv_file)
    assert len(summary["added"]) == 2
    assert len(summary["skipped"]) == 1
    assert summary["skipped"][0]["line"] == "3"  # header is line 1


def test_import_recipients_rejects_oversized_file(tmp_path: Path, monkeypatch) -> None:
    import phish_pond.models as m

    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "C", "S", "invoice_nudge.html")
    monkeypatch.setattr(m, "MAX_ROSTER_BYTES", 10)
    csv_file = tmp_path / "big.csv"
    csv_file.write_text("email,name\n" + "a@example.com,Person\n" * 10, encoding="utf-8")
    with pytest.raises(ValidationError, match="larger than"):
        import_recipients(db, campaign.id, csv_file)


# --------------------------------------------------------------------------- #
# Per-recipient report
# --------------------------------------------------------------------------- #
def test_recipient_report_marks_open_and_click(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "C", "S", "invoice_nudge.html")
    clicker = add_recipient(db, campaign.id, "click@example.com", "Clicker")
    add_recipient(db, campaign.id, "quiet@example.com", "Quiet")
    record_event(db, clicker.token, "opened")
    record_event(db, clicker.token, "clicked")

    report = {r["email"]: r for r in recipient_report(db, campaign.id)}
    assert report["click@example.com"]["clicked_at"] is not None
    assert report["quiet@example.com"]["clicked_at"] is None


# --------------------------------------------------------------------------- #
# CLI: authorization gate + JSON purity
# --------------------------------------------------------------------------- #
def test_send_real_without_allowlist_is_refused(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "C", "S", "invoice_nudge.html")
    add_recipient(db, campaign.id, "a@example.com", "A")
    # --authorized-training but no --allow-domain: must refuse before any network.
    rc = main(["--db", str(db), "send-campaign", "--campaign-id", str(campaign.id), "--authorized-training"])
    assert rc == 1
    assert campaign_stats(db)[0]["sent"] == 0  # nothing was sent


def test_send_dry_run_returns_zero(tmp_path: Path) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "C", "S", "invoice_nudge.html")
    add_recipient(db, campaign.id, "a@example.com", "A")
    rc = main(["--db", str(db), "send-campaign", "--campaign-id", str(campaign.id)])
    assert rc == 0


def test_stats_json_is_pure(tmp_path: Path, capsys) -> None:
    db = tmp_path / "pond.sqlite3"
    campaign = create_campaign(db, "Q", "S", "invoice_nudge.html")
    add_recipient(db, campaign.id, "a@example.com", "A")
    rc = main(["--db", str(db), "--json", "stats"])
    assert rc == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)  # must parse cleanly with zero decoration
    assert parsed[0]["name"] == "Q"


def test_bad_command_input_exits_one_without_traceback(tmp_path: Path, capsys) -> None:
    db = tmp_path / "pond.sqlite3"
    rc = main(["--db", str(db), "add-recipient", "--campaign-id", "1", "--email", "bad", "--name", "X"])
    assert rc == 1
