# 🎣 phish-pond

**Authorized, consent-based phishing-awareness simulator — humanely bounded.**

Phish Pond runs *internal* phishing-awareness exercises and tracks the outcomes so
security teams can measure and improve, not just vibe. It creates campaigns, renders
deliberately benign email templates, records opens and clicks against per-recipient
tokens, and lands users on a coaching page — it **never** collects credentials,
impersonates a brand, or targets anyone you don't own or aren't contracted to test.

It's one of ten tools in a defensive-security suite that share a look and feel. Under
the hood it's small and boring on purpose: SQLite, a stdlib SMTP sender, a tiny Flask
app, and a `rich` CLI.

---

## Why it exists

Screenshots and "I think people are more careful now" are not metrics. Phish Pond
records recipients and events (`sent` / `opened` / `clicked`) in SQLite so you can
report open/click rates per campaign, follow up with individuals who need coaching,
and show a trend over time — with dry-run as the default so nobody accidentally
turns the mail server into a chaos cannon.

---

## How it works (data flow)

```
create-campaign ─▶ campaigns table
add-recipient   ─▶ recipients table  (unique uuid4 token per person)
import-recipients (CSV, validated, size-capped)

send-campaign ──▶ render_email(template, recipient, base_url)
                    ├─ template path is validated (no traversal)
                    ├─ display_name is HTML-escaped
                    └─ injects: /t/<token>.gif  and  /c/<token>
                  dry-run (default): prints the message, sends nothing
                  --authorized-training + --allow-domain: delivers over SMTP,
                    records a 'sent' event per delivered message

serve (Flask) ──▶ GET /t/<token>.gif  → records 'opened', returns 1x1 pixel
                  GET /c/<token>       → records 'clicked', 302 → /training
                  GET /                → dashboard (open/click rates)
                  GET /training        → coaching page
                  GET /healthz         → {"status":"ok"}

stats / report ─▶ aggregate events into per-campaign and per-recipient views
```

**Metrics are counted by *distinct recipient*, not by raw event.** A tracking pixel
that a mail client prefetches five times is still one person who opened — so open and
click rates always stay within 0–100%.

### Data model

| Table | Columns |
| --- | --- |
| `campaigns` | `id`, `name`, `subject`, `template`, `created_at` |
| `recipients` | `id`, `campaign_id` (FK), `email`, `display_name`, `token` (unique), `created_at` |
| `events` | `id`, `recipient_id` (FK), `event_type` (`sent`/`opened`/`clicked`), `user_agent`, `ip_address`, `created_at` |

### HTTP endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Campaign dashboard. |
| `GET` | `/t/<token>.gif` | Tracking pixel — records an `opened` event. |
| `GET` | `/c/<token>` | Records a `clicked` event, redirects to `/training`. |
| `GET` | `/training` | Awareness coaching page. |
| `GET` | `/healthz` | Liveness probe. |

Unknown or malformed tokens are ignored (the pixel still returns 200 so valid tokens
aren't distinguishable), and every response carries `X-Content-Type-Options`,
`X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.

---

## Setup

Python 3.11+ (tested on 3.13). From the project folder:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .                   # optional: gives you the `phish-pond` command
cp .env.example .env
```

There is no editable install required to run from source — set `PYTHONPATH=src` and
invoke the module directly:

```bash
PYTHONPATH=src python -m phish_pond.cli init-db
```

The examples below use the short `phish-pond` form; substitute
`PYTHONPATH=src python -m phish_pond.cli` if you skipped `pip install -e .`.

Configuration is read from flags or environment (see `.env.example`):
`PHISH_POND_DB`, `PHISH_POND_BASE_URL`, `PHISH_POND_SMTP_HOST/PORT/USER/PASSWORD`,
`PHISH_POND_FROM`, `PHISH_POND_ALLOWED_DOMAINS` (comma-separated allowlist).

---

## CLI

Every command prints a compact branded header, renders results with `rich`, and
supports two global flags:

- `--json` — pure JSON to stdout, zero decoration (for scripts / `jq`).
- `--plain` / `--no-color` — unstyled text. Also honors `NO_COLOR` and auto-degrades
  when output isn't a TTY. JSON is always pure regardless.

### `init-db`
Create the SQLite tables (also happens lazily on first write).
```bash
phish-pond init-db
```

### `create-campaign`
```bash
phish-pond create-campaign --name "Q3 Awareness" --subject "Invoice needs review"
# Created campaign #1: Q3 Awareness
```

### `add-recipient`
Validates the email and confirms the campaign exists before inserting.
```bash
phish-pond add-recipient --campaign-id 1 --email analyst@corp.example.com --name "Analyst"
```

### `import-recipients`
Bulk-load a roster from a CSV with `email` and `name` columns (headers are
case-insensitive; `display_name` also accepted). Invalid rows are skipped and
reported — one typo never sinks the batch. Files over 5 MB are refused.
```bash
phish-pond import-recipients --campaign-id 1 --csv team.csv
```
```
Imported 2 recipient(s) into campaign #1.
                      Skipped rows
┌──────┬────────┬───────────────────────────────────────┐
│ Line │ Email  │ Reason                                │
├──────┼────────┼───────────────────────────────────────┤
│    4 │ broken │ 'broken' is not a valid email address │
└──────┴────────┴───────────────────────────────────────┘
```

### `send-campaign`
Renders the campaign (dry-run, the default) or delivers it over SMTP. **Real delivery
requires `--authorized-training` *and* a recipient-domain allowlist** (`--allow-domain`,
repeatable, or `PHISH_POND_ALLOWED_DOMAINS`). Recipients outside the allowlist are
skipped and reported. `--rate-limit` throttles the relay; `--max-recipients` caps a
blast; `--no-starttls` is for trusted local test relays only.

```bash
# Safe by default: render everything, send nothing.
phish-pond send-campaign --campaign-id 1

# Authorized live send to owned domains only.
phish-pond send-campaign --campaign-id 1 --authorized-training \
    --allow-domain corp.example.com \
    --smtp-host relay.internal --from-address security-training@corp.example.com
```
```
╭─ Send summary ───────────────────────────────────────╮
│ 12 messages delivered                                │
│ 1 recipients skipped (domain not allowed: gmail.com) │
╰──────────────────────────────────────────────────────╯
```

### `stats`
Per-campaign rollup. Click rate is color-coded as a coaching signal (green < 10% <
yellow < 30% ≤ red). Add `--campaign-id` to focus one.
```bash
phish-pond stats
phish-pond stats --json | jq '.[0].clicked'
```
```
                              Campaign telemetry
┌───┬───────────────┬────────────┬──────┬────────┬─────────┬────────┬─────────┐
│ # │ Campaign      │ Recipients │ Sent │ Opened │ Clicked │ Open % │ Click % │
├───┼───────────────┼────────────┼──────┼────────┼─────────┼────────┼─────────┤
│ 1 │ Q3 Awareness  │          2 │    2 │      2 │       1 │   100% │     50% │
└───┴───────────────┴────────────┴──────┴────────┴─────────┴────────┴─────────┘
```

### `report`
Per-recipient engagement for one campaign, for training follow-up (who opened/clicked
and when).
```bash
phish-pond report --campaign-id 1
```
```
                    #1 Q3 Awareness — recipient report
┌──────────────────────────┬─────────┬────────┬─────────┬───────────────────────────┐
│ Email                    │ Name    │ Opened │ Clicked │ Clicked at                │
├──────────────────────────┼─────────┼────────┼─────────┼───────────────────────────┤
│ analyst@corp.example.com │ Analyst │   ✓    │    ✓    │ 2026-07-05T11:54:11+00:00 │
│ lead@corp.example.com    │ Lead    │   ✓    │    –    │                           │
└──────────────────────────┴─────────┴────────┴─────────┴───────────────────────────┘
```

### `list-campaigns` / `list-templates`
```bash
phish-pond list-campaigns
phish-pond list-templates
```

### `serve`
Runs the Flask dashboard and tracking endpoints. **Binds `127.0.0.1` by default.**
```bash
phish-pond serve --host 127.0.0.1 --port 5062
```
Binding to a non-loopback host prints a warning (you're exposing tracking + dashboard
to the network), and `--debug` prints a loud warning because Flask's debugger is an
interactive RCE surface — never expose it.

For local SMTP testing (no TLS), use a debugging server and `--no-starttls`:
```bash
python -m smtpd -c DebuggingServer -n localhost:1025
```

---

## Safety & authorization

This is a **defensive** tool for systems and people you own or are explicitly
contracted to test. It is built to make the wrong thing hard:

- **Dry-run is the default.** Nothing is delivered without `--authorized-training`.
- **Authorized-targets-only gate.** A live send is refused unless you provide a
  recipient-domain allowlist; out-of-scope addresses are skipped, not sent.
- **No credential collection, ever.** Links lead to a coaching page. Emails carry an
  `X-Phish-Pond: authorized-awareness-simulation` header so the raw message can't be
  mistaken for a real attack.
- **Hostile-input handling.** Email addresses are validated (rejecting header
  injection), template names are validated against path traversal, display names are
  HTML-escaped, and the CSV roster is size-capped.
- **No secrets in output.** SMTP passwords come from env/flags and are never logged.
  Prefer `PHISH_POND_SMTP_PASSWORD` over `--smtp-password` (process lists are public).
- **Safe web defaults.** Loopback bind, security headers, token-shape validation, and
  no reflected redirects.

Get written authorization before any live campaign. Coach, don't shame — the report
view is for follow-up, not a leaderboard.

---

## Tests

```bash
PYTHONPATH=src python -m pytest -q
```

Fast and dependency-light — no network, no sleeps. Coverage includes distinct-recipient
metric counting, email validation, template path-traversal rejection, HTML escaping,
CSV import (added/skipped/oversized), the per-recipient report, the send authorization
gate, and JSON-output purity.
```
