# Phish Pond

Phish Pond is a consent-based phishing-awareness training service. It creates internal campaigns, renders benign email templates, tracks opens and clicks, and sends users to a training page instead of collecting credentials. It is built for Kali Linux and Parrot OS labs, security teams, and consultants who need repeatable awareness exercises without crossing ethical wires.

## Phase 1: Architecture & Planning

**Problem solved:** Security teams need measurable awareness training. Screenshots and vibes are not metrics. Phish Pond records campaign recipients and events in SQLite so teams can track improvement over time.

**High-level structure**

```text
phish-pond/
  src/phish_pond/
    models.py          # SQLite schema and campaign/event functions
    mailer.py          # HTML rendering and SMTP delivery
    cli.py             # campaign management CLI
    app.py             # Flask dashboard and tracking routes
    templates/         # dashboard and training page
    email_templates/   # benign awareness templates
  tests/
```

**API endpoints**

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Campaign dashboard. |
| `GET` | `/t/<token>.gif` | Tracking pixel that records an open event. |
| `GET` | `/c/<token>` | Records a click and redirects to training. |
| `GET` | `/training` | Awareness coaching page. |

**Database schema**

- `campaigns`: campaign name, subject, template, creation time.
- `recipients`: campaign ID, email, display name, unique token.
- `events`: recipient ID, event type (`sent`, `opened`, `clicked`), user agent, IP, timestamp.

**Edge cases and blockers**

- Email clients may block tracking pixels, so open rates are directional.
- SMTP sending requires `--authorized-training`; dry-run rendering is default.
- This tool must not be used for credential collection, impersonation, or non-consensual campaigns.

## Phase 2: Scaffolding & Setup

```bash
cd phish-pond
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
cp .env.example .env
phish-pond init-db
```

For local SMTP testing:

```bash
python3 -m smtpd -c DebuggingServer -n localhost:1025
```

## Phase 3: Core Implementation

- `models.py` owns all database reads/writes.
- `mailer.py` renders HTML templates and sends SMTP messages.
- `app.py` records telemetry and shows the dashboard.
- `cli.py` exposes campaign setup, recipient management, dry-run rendering, and SMTP sending.

## Phase 4: Testing & Verification

```bash
cd phish-pond
source .venv/bin/activate
pytest -q
phish-pond create-campaign --name "Quarterly Training" --subject "Security awareness check"
phish-pond add-recipient --campaign-id 1 --email analyst@example.com --name Analyst
phish-pond send-campaign --campaign-id 1
phish-pond serve --host 127.0.0.1 --port 5062
```

Open `http://127.0.0.1:5062`.

## Phase 5: Documentation

**Prerequisites:** Python 3.11+, Flask, SQLite, optional SMTP relay.

**CLI examples**

```bash
phish-pond stats
phish-pond send-campaign --campaign-id 1
phish-pond send-campaign --campaign-id 1 --authorized-training
```

**Business value:** Phish Pond gives security leaders measurable awareness data while keeping simulations humane and bounded. It supports training outcomes, audit evidence, consulting deliverables, and trend reporting without turning your mail server into a tiny chaos cannon.

