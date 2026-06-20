from __future__ import annotations

import argparse
import os
import sys

from .mailer import render_email, send_message
from .models import add_recipient, campaign_stats, create_campaign, get_campaign, init_db, list_recipients


def env(name: str, default: str) -> str:
    return os.getenv(name, default)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="phish-pond", description="Internal phishing-awareness simulator.")
    parser.add_argument("--db", default=env("PHISH_POND_DB", "phish_pond.sqlite3"), help="SQLite database path.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Create database tables.")

    campaign = sub.add_parser("create-campaign", help="Create a training campaign.")
    campaign.add_argument("--name", required=True)
    campaign.add_argument("--subject", required=True)
    campaign.add_argument("--template", default="invoice_nudge.html")

    recipient = sub.add_parser("add-recipient", help="Add a recipient to a campaign.")
    recipient.add_argument("--campaign-id", type=int, required=True)
    recipient.add_argument("--email", required=True)
    recipient.add_argument("--name", required=True)

    send = sub.add_parser("send-campaign", help="Render or send campaign emails.")
    send.add_argument("--campaign-id", type=int, required=True)
    send.add_argument("--base-url", default=env("PHISH_POND_BASE_URL", "http://127.0.0.1:5062"))
    send.add_argument("--smtp-host", default=env("PHISH_POND_SMTP_HOST", "localhost"))
    send.add_argument("--smtp-port", type=int, default=int(env("PHISH_POND_SMTP_PORT", "1025")))
    send.add_argument("--from-address", default=env("PHISH_POND_FROM", "training@example.com"))
    send.add_argument("--smtp-user", default=env("PHISH_POND_SMTP_USER", ""))
    send.add_argument("--smtp-password", default=env("PHISH_POND_SMTP_PASSWORD", ""))
    send.add_argument("--authorized-training", action="store_true", help="Required to send mail over SMTP.")

    sub.add_parser("stats", help="Show campaign statistics.")

    serve = sub.add_parser("serve", help="Run the Flask dashboard.")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5062)
    serve.add_argument("--debug", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init-db":
            init_db(args.db)
            print(f"Initialized {args.db}")
            return 0
        if args.command == "create-campaign":
            campaign = create_campaign(args.db, args.name, args.subject, args.template)
            print(f"Created campaign #{campaign.id}: {campaign.name}")
            return 0
        if args.command == "add-recipient":
            recipient = add_recipient(args.db, args.campaign_id, args.email, args.name)
            print(f"Added recipient #{recipient.id}: {recipient.email}")
            return 0
        if args.command == "send-campaign":
            dry_run = not args.authorized_training
            if dry_run:
                print("Dry-run mode: rendered messages only. Add --authorized-training to send via SMTP.")
            campaign = get_campaign(args.db, args.campaign_id)
            for recipient in list_recipients(args.db, args.campaign_id):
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
                    dry_run=dry_run,
                )
                print(output)
            return 0
        if args.command == "stats":
            for row in campaign_stats(args.db):
                print(
                    f"#{row['id']} {row['name']}: recipients={row['recipients']} "
                    f"sent={row['sent']} opened={row['opened']} clicked={row['clicked']}"
                )
            return 0
        if args.command == "serve":
            from .app import create_app

            app = create_app(args.db)
            app.run(host=args.host, port=args.port, debug=args.debug)
            return 0
    except Exception as exc:
        print(f"phish-pond: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
