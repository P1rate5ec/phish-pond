from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .mailer import available_templates, render_email, send_message
from .models import (
    ValidationError,
    add_recipient,
    campaign_stats,
    create_campaign,
    email_domain,
    get_campaign,
    import_recipients,
    init_db,
    list_campaigns,
    list_recipients,
    recipient_report,
)
from .ui import banner, make_console


def env(name: str, default: str) -> str:
    return os.getenv(name, default)


# --------------------------------------------------------------------------- #
# Argument parsing
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phish-pond",
        description="Internal, consent-based phishing-awareness simulator.",
        epilog=(
            "Examples:\n"
            "  phish-pond init-db\n"
            "  phish-pond create-campaign --name 'Q3 Training' --subject 'Security check'\n"
            "  phish-pond import-recipients --campaign-id 1 --csv roster.csv\n"
            "  phish-pond send-campaign --campaign-id 1            # dry-run render\n"
            "  phish-pond stats --json | jq\n"
            "\nAuthorized use only: run simulations against people and mail systems you own\n"
            "or are explicitly contracted to test. This tool never collects credentials."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--db", default=env("PHISH_POND_DB", "phish_pond.sqlite3"), help="SQLite database path.")
    parser.add_argument("--json", action="store_true", help="Emit pure JSON to stdout (no styling). Great for scripts.")
    parser.add_argument("--plain", "--no-color", dest="plain", action="store_true", help="Disable colors/box-drawing.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Create database tables.")

    campaign = sub.add_parser("create-campaign", help="Create a training campaign.", description="Create a training campaign.")
    campaign.add_argument("--name", required=True)
    campaign.add_argument("--subject", required=True)
    campaign.add_argument("--template", default="invoice_nudge.html", help="Email template filename (see list-templates).")

    recipient = sub.add_parser("add-recipient", help="Add a recipient to a campaign.")
    recipient.add_argument("--campaign-id", type=int, required=True)
    recipient.add_argument("--email", required=True)
    recipient.add_argument("--name", required=True)

    imp = sub.add_parser(
        "import-recipients",
        help="Bulk-add recipients from a CSV (email,name columns).",
        description="Bulk-add recipients from a CSV file with 'email' and 'name' columns.",
        epilog="Example:\n  phish-pond import-recipients --campaign-id 1 --csv team.csv",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    imp.add_argument("--campaign-id", type=int, required=True)
    imp.add_argument("--csv", required=True, help="Path to a UTF-8 CSV roster (max 5 MB).")

    send = sub.add_parser(
        "send-campaign",
        help="Render (dry-run) or send campaign emails.",
        description=(
            "Render campaign emails (default, safe) or deliver them over SMTP.\n"
            "Real delivery requires --authorized-training AND a recipient-domain allowlist."
        ),
        epilog=(
            "Examples:\n"
            "  phish-pond send-campaign --campaign-id 1                      # dry-run\n"
            "  phish-pond send-campaign --campaign-id 1 --authorized-training \\\n"
            "      --allow-domain corp.example.com --smtp-host relay.internal"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    send.add_argument("--campaign-id", type=int, required=True)
    send.add_argument("--base-url", default=env("PHISH_POND_BASE_URL", "http://127.0.0.1:5062"))
    send.add_argument("--smtp-host", default=env("PHISH_POND_SMTP_HOST", "localhost"))
    send.add_argument("--smtp-port", type=int, default=int(env("PHISH_POND_SMTP_PORT", "1025")))
    send.add_argument("--from-address", default=env("PHISH_POND_FROM", "training@example.com"))
    send.add_argument("--smtp-user", default=env("PHISH_POND_SMTP_USER", ""))
    send.add_argument("--smtp-password", default=env("PHISH_POND_SMTP_PASSWORD", ""))
    send.add_argument("--authorized-training", action="store_true", help="Required to actually send mail over SMTP.")
    send.add_argument(
        "--allow-domain",
        action="append",
        default=None,
        metavar="DOMAIN",
        help="Allow sending to this recipient domain (repeatable). Also reads PHISH_POND_ALLOWED_DOMAINS.",
    )
    send.add_argument("--no-starttls", dest="starttls", action="store_false", help="Skip STARTTLS (trusted local test relays only).")
    send.add_argument("--rate-limit", type=float, default=0.0, metavar="SECONDS", help="Delay between real sends (throttle your relay).")
    send.add_argument("--max-recipients", type=int, default=0, metavar="N", help="Refuse to send to more than N recipients (0 = no cap).")

    stats = sub.add_parser("stats", help="Show campaign statistics.")
    stats.add_argument("--campaign-id", type=int, default=None, help="Limit to one campaign.")

    sub.add_parser("list-campaigns", help="List all campaigns.")
    sub.add_parser("list-templates", help="List available email templates.")

    report = sub.add_parser("report", help="Per-recipient engagement for one campaign.")
    report.add_argument("--campaign-id", type=int, required=True)

    serve = sub.add_parser("serve", help="Run the Flask dashboard (binds 127.0.0.1 by default).")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5062)
    serve.add_argument("--debug", action="store_true", help="Enable Flask debugger. Never use on a shared/exposed host.")
    return parser


# --------------------------------------------------------------------------- #
# Rendering helpers
# --------------------------------------------------------------------------- #
def _pct(part: int, whole: int) -> float:
    return (part / whole * 100.0) if whole else 0.0


def _click_style(click_rate: float) -> str:
    # Higher click rate = more people took the bait = worse. Colour is a coaching
    # signal, not a scoreboard: red means "this group needs a refresher".
    if click_rate >= 30:
        return "danger"
    if click_rate >= 10:
        return "warn"
    return "ok"


def _print_json(payload: object) -> None:
    # Pure stdout, zero decoration — the machine-readable contract.
    json.dump(payload, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _render_stats(console, rows: list[dict]) -> None:
    from rich.table import Table

    if not rows:
        console.print("[muted]No campaigns yet. Quiet water, clean logs.[/muted]")
        return
    table = Table(title="Campaign telemetry", header_style="heading", expand=False)
    table.add_column("#", justify="right", style="muted")
    table.add_column("Campaign", style="primary")
    table.add_column("Recipients", justify="right")
    table.add_column("Sent", justify="right")
    table.add_column("Opened", justify="right", style="accent")
    table.add_column("Clicked", justify="right")
    table.add_column("Open %", justify="right")
    table.add_column("Click %", justify="right")
    for r in rows:
        recips = int(r["recipients"])
        open_rate = _pct(int(r["opened"]), recips)
        click_rate = _pct(int(r["clicked"]), recips)
        cstyle = _click_style(click_rate)
        table.add_row(
            str(r["id"]),
            f"{r['name']}\n[muted]{r['subject']}[/muted]",
            str(recips),
            str(r["sent"]),
            str(r["opened"]),
            f"[{cstyle}]{r['clicked']}[/{cstyle}]",
            f"{open_rate:.0f}%",
            f"[{cstyle}]{click_rate:.0f}%[/{cstyle}]",
        )
    console.print(table)


# --------------------------------------------------------------------------- #
# Command handlers
# --------------------------------------------------------------------------- #
def _resolve_allowlist(args) -> list[str]:
    domains = list(args.allow_domain or [])
    env_domains = env("PHISH_POND_ALLOWED_DOMAINS", "")
    domains += [d for d in (p.strip() for p in env_domains.split(",")) if d]
    # Normalize: lowercase, drop a leading '@' or '*.' someone might paste in.
    out = []
    for d in domains:
        d = d.strip().lower().lstrip("@")
        if d.startswith("*."):
            d = d[2:]
        if d:
            out.append(d)
    return sorted(set(out))


def _domain_allowed(domain: str, allowlist: list[str]) -> bool:
    # Exact match or a subdomain of an allowed apex (corp.example.com ⊂ example.com).
    return any(domain == a or domain.endswith("." + a) for a in allowlist)


def _cmd_send(args, console, want_json: bool) -> int:
    campaign = get_campaign(args.db, args.campaign_id)
    recipients = list_recipients(args.db, args.campaign_id)
    dry_run = not args.authorized_training
    allowlist = _resolve_allowlist(args)

    if not recipients:
        msg = f"Campaign #{campaign.id} has no recipients. Add some with add-recipient or import-recipients."
        if want_json:
            _print_json({"campaign": campaign.id, "mode": "dry-run" if dry_run else "send", "error": msg})
        else:
            console.print(f"[warn]{msg}[/warn]")
        return 1

    # Authorization gate for real delivery. The allowlist is the "authorized
    # targets only" acknowledgement made concrete: no allowlist, no send.
    if not dry_run and not allowlist:
        msg = (
            "Refusing to send: no recipient-domain allowlist. Real delivery requires "
            "--allow-domain corp.example.com (repeatable) or PHISH_POND_ALLOWED_DOMAINS. "
            "Only target domains you own or are contracted to test."
        )
        if want_json:
            _print_json({"campaign": campaign.id, "mode": "send", "error": msg})
        else:
            console.print(f"[danger]{msg}[/danger]")
        return 1

    # Partition recipients by whether their domain is authorized. In dry-run we
    # still render everyone (no network) but flag out-of-scope addresses.
    to_send, blocked = [], []
    for r in recipients:
        if not allowlist or _domain_allowed(email_domain(r.email), allowlist):
            to_send.append(r)
        else:
            blocked.append(r)

    if not dry_run and args.max_recipients and len(to_send) > args.max_recipients:
        msg = f"Refusing to send: {len(to_send)} recipients exceeds --max-recipients={args.max_recipients}."
        if want_json:
            _print_json({"campaign": campaign.id, "mode": "send", "error": msg})
        else:
            console.print(f"[danger]{msg}[/danger]")
        return 1

    if not dry_run and not want_json:
        # Prominent operator-facing consent notice on the one path that touches a
        # network and real inboxes.
        from rich.panel import Panel

        console.print(
            Panel(
                f"Sending [primary]{len(to_send)}[/primary] live emails via "
                f"[primary]{args.smtp_host}:{args.smtp_port}[/primary]\n"
                f"Allowed domains: [ok]{', '.join(allowlist)}[/ok]\n"
                "You are asserting these are authorized targets.",
                title="[danger]LIVE SEND[/danger]",
                border_style="danger",
            )
        )

    results = []
    progress_desc = "Rendering" if dry_run else "Sending"
    iterator = _with_progress(console, to_send, progress_desc, want_json)
    for i, recipient in enumerate(iterator):
        try:
            html = render_email(campaign.template, recipient, args.base_url)
            output = send_message(
                db_path=args.db,
                smtp_host=args.smtp_host,
                smtp_port=args.smtp_port,
                sender=args.from_address,
                recipient=recipient,
                subject=campaign.subject,
                html=html,
                smtp_user=args.smtp_user or None,
                smtp_password=args.smtp_password or None,
                starttls=args.starttls,
                dry_run=dry_run,
            )
        except Exception as exc:  # keep going: one bad address shouldn't halt a batch
            results.append({"email": recipient.email, "status": "error", "detail": str(exc)})
            continue
        results.append({"email": recipient.email, "status": "rendered" if dry_run else "sent", "message": output if dry_run else None})
        # Throttle only real sends; never sleep in dry-run (and thus never in tests).
        if not dry_run and args.rate_limit > 0 and i < len(to_send) - 1:
            time.sleep(args.rate_limit)

    payload = {
        "campaign": campaign.id,
        "mode": "dry-run" if dry_run else "send",
        "sent": sum(1 for r in results if r["status"] == "sent"),
        "rendered": sum(1 for r in results if r["status"] == "rendered"),
        "errors": sum(1 for r in results if r["status"] == "error"),
        "blocked": [{"email": b.email, "domain": email_domain(b.email)} for b in blocked],
        "results": results,
    }
    if want_json:
        _print_json(payload)
        return 0

    _render_send_summary(console, payload, dry_run)
    return 0


def _with_progress(console, items, description, want_json):
    # No spinner when piping/plain/json — it would corrupt output or add noise.
    if want_json or not console.is_terminal:
        return list(items)
    from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn

    items = list(items)

    def gen():
        with Progress(
            SpinnerColumn(style="accent"),
            TextColumn("[primary]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            console=console,
            transient=True,
        ) as progress:
            task = progress.add_task(description, total=len(items))
            for item in items:
                yield item
                progress.advance(task)

    return gen()


def _render_send_summary(console, payload: dict, dry_run: bool) -> None:
    from rich.panel import Panel

    lines = []
    if dry_run:
        lines.append(f"[ok]{payload['rendered']}[/ok] messages rendered (dry-run, nothing sent)")
        lines.append("[muted]Add --authorized-training + --allow-domain to deliver.[/muted]")
    else:
        lines.append(f"[ok]{payload['sent']}[/ok] messages delivered")
    if payload["errors"]:
        lines.append(f"[danger]{payload['errors']}[/danger] errors")
    if payload["blocked"]:
        doms = ", ".join(sorted({b["domain"] for b in payload["blocked"]}))
        lines.append(f"[warn]{len(payload['blocked'])}[/warn] recipients skipped (domain not allowed: {doms})")
    console.print(Panel("\n".join(lines), title="Send summary", border_style="accent", expand=False))


def _cmd_report(args, console, want_json: bool) -> int:
    campaign = get_campaign(args.db, args.campaign_id)
    rows = recipient_report(args.db, args.campaign_id)
    if want_json:
        _print_json({"campaign": campaign.id, "name": campaign.name, "recipients": rows})
        return 0
    from rich.table import Table

    from .ui import supports_unicode

    uni = supports_unicode(console)
    yes, no = ("✓", "–") if uni else ("yes", "-")
    dash = "—" if uni else "-"
    table = Table(title=f"#{campaign.id} {campaign.name} {dash} recipient report", header_style="heading")
    table.add_column("Email", style="primary")
    table.add_column("Name")
    table.add_column("Opened", justify="center")
    table.add_column("Clicked", justify="center")
    table.add_column("Clicked at", style="muted")
    for r in rows:
        opened = f"[ok]{yes}[/ok]" if r["opened_at"] else f"[muted]{no}[/muted]"
        clicked = f"[danger]{yes}[/danger]" if r["clicked_at"] else f"[muted]{no}[/muted]"
        table.add_row(r["email"], r["display_name"], opened, clicked, r["clicked_at"] or "")
    console.print(table)
    return 0


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    want_json = getattr(args, "json", False)
    console = make_console(plain=getattr(args, "plain", False))
    # One header per invocation, suppressed for JSON so stdout stays pure.
    if not want_json and args.command != "serve":
        banner(console)

    try:
        if args.command == "init-db":
            init_db(args.db)
            _emit(console, want_json, {"db": args.db, "status": "initialized"}, f"[ok]Initialized[/ok] {args.db}")
            return 0

        if args.command == "create-campaign":
            campaign = create_campaign(args.db, args.name, args.subject, args.template)
            _emit(
                console,
                want_json,
                {"id": campaign.id, "name": campaign.name, "template": campaign.template},
                f"[ok]Created[/ok] campaign [primary]#{campaign.id}[/primary]: {campaign.name}",
            )
            return 0

        if args.command == "add-recipient":
            recipient = add_recipient(args.db, args.campaign_id, args.email, args.name)
            _emit(
                console,
                want_json,
                {"id": recipient.id, "email": recipient.email, "campaign_id": recipient.campaign_id},
                f"[ok]Added[/ok] recipient [primary]#{recipient.id}[/primary]: {recipient.email}",
            )
            return 0

        if args.command == "import-recipients":
            summary = import_recipients(args.db, args.campaign_id, args.csv)
            added = summary["added"]
            skipped = summary["skipped"]
            if want_json:
                _print_json(
                    {
                        "campaign": args.campaign_id,
                        "added": [{"id": r.id, "email": r.email} for r in added],
                        "skipped": skipped,
                    }
                )
                return 0
            console.print(f"[ok]Imported[/ok] {len(added)} recipient(s) into campaign #{args.campaign_id}.")
            if skipped:
                from rich.table import Table

                table = Table(title="Skipped rows", header_style="heading")
                table.add_column("Line", justify="right", style="muted")
                table.add_column("Email")
                table.add_column("Reason", style="warn")
                for s in skipped:
                    table.add_row(s["line"], s["email"] or "[muted](blank)[/muted]", s["reason"])
                console.print(table)
            return 0

        if args.command == "send-campaign":
            if not want_json:
                # dry-run reminder up front so the operator is never surprised.
                if not args.authorized_training:
                    console.print("[muted]Dry-run mode: rendering only. Add --authorized-training to send.[/muted]")
            return _cmd_send(args, console, want_json)

        if args.command == "stats":
            rows = campaign_stats(args.db)
            if args.campaign_id is not None:
                rows = [r for r in rows if int(r["id"]) == args.campaign_id]
            if want_json:
                _print_json(rows)
                return 0
            _render_stats(console, rows)
            return 0

        if args.command == "list-campaigns":
            campaigns = list_campaigns(args.db)
            if want_json:
                _print_json([c.__dict__ for c in campaigns])
                return 0
            if not campaigns:
                console.print("[muted]No campaigns yet.[/muted]")
                return 0
            from rich.table import Table

            table = Table(title="Campaigns", header_style="heading")
            table.add_column("#", justify="right", style="muted")
            table.add_column("Name", style="primary")
            table.add_column("Subject")
            table.add_column("Template", style="accent")
            table.add_column("Created", style="muted")
            for c in campaigns:
                table.add_row(str(c.id), c.name, c.subject, c.template, c.created_at)
            console.print(table)
            return 0

        if args.command == "list-templates":
            templates = available_templates()
            if want_json:
                _print_json(templates)
                return 0
            from rich.tree import Tree

            tree = Tree("[heading]Email templates[/heading]")
            for t in templates:
                tree.add(f"[accent]{t}[/accent]")
            console.print(tree)
            return 0

        if args.command == "report":
            return _cmd_report(args, console, want_json)

        if args.command == "serve":
            if args.host not in ("127.0.0.1", "localhost", "::1"):
                # Binding beyond loopback exposes tracking + dashboard to the LAN.
                console.print(
                    f"[warn]Binding to {args.host}: the dashboard and tracking endpoints will be reachable "
                    "off-host. Ensure this is an authorized, access-controlled deployment.[/warn]"
                )
            if args.debug:
                console.print("[danger]Flask debug mode is ON (interactive debugger). Do not expose this host.[/danger]")
            from .app import create_app

            app = create_app(args.db)
            app.run(host=args.host, port=args.port, debug=args.debug)
            return 0
    except (ValidationError, ValueError, FileNotFoundError, RuntimeError) as exc:
        # Expected, operator-facing failures: clean one-liner, no traceback.
        _fail(console, want_json, str(exc))
        return 1
    except Exception as exc:  # unexpected: still no traceback leak to stdout
        _fail(console, want_json, f"unexpected error: {exc}")
        return 1
    return 1


def _emit(console, want_json: bool, payload: dict, styled: str) -> None:
    if want_json:
        _print_json(payload)
    else:
        console.print(styled)


def _fail(console, want_json: bool, message: str) -> None:
    if want_json:
        json.dump({"error": message}, sys.stdout)
        sys.stdout.write("\n")
    else:
        # Errors go to stderr so they never pollute a captured stdout stream.
        err = make_console(stderr=True)
        err.print(f"[danger]phish-pond:[/danger] {message}")


if __name__ == "__main__":
    raise SystemExit(main())
