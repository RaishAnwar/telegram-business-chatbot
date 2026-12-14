# Telegram Business Chatbot

A lightweight Telegram chatbot for a local service business — a dental
clinic, salon, gym, coaching center, or similar. Customers tap inline
buttons to see services, pricing, opening hours, and location, and can
leave their name and phone number to request an appointment. Every
request is saved as a lead the business can follow up on.

> **Concept / demo project.** The business in `config.example.json`
> ("Brightpath Dental Studio", Austin, TX) is fictional, and all prices
> and contact details are illustrative. Point the config at a real
> business to use it for real. No live bot is deployed from this repo.

Built with the Python standard library only — no third-party packages,
no database, no build step.

## Features

- **Button menu** — Services, Pricing, Opening Hours, Location & Contact,
  answered instantly, 24/7.
- **Appointment lead capture** — a short two-step flow (name, then phone)
  with phone-number validation, re-prompts for invalid input, a retry
  limit, and `/cancel` at any point.
- **Duplicate protection** — the same phone number is never saved twice;
  the customer is told their earlier request is already on file.
- **Reliable lead storage** — leads are written atomically to
  `leads.json`; a corrupted file is quarantined (renamed with a
  `.corrupt-<timestamp>` suffix) instead of crashing the bot or losing
  data silently.
- **Config-driven** — business name, services, prices, hours, address,
  and phone all live in one JSON file. The config is validated at
  startup and errors name the exact missing field.
- **Graceful failure handling** — Telegram API and network errors are
  logged and retried; one failed message or malformed update never
  stops the bot for other customers.
- **Secret hygiene** — the bot token comes from an environment variable
  only. It is never in code, config, or git (see `.gitignore`).

## Quick start

### 1. Create your bot with BotFather

1. Open Telegram and message **[@BotFather](https://t.me/BotFather)**.
2. Send `/newbot` and follow the prompts (display name, then a unique
   username ending in `bot`).
3. BotFather replies with an API token. Treat it like a password —
   anyone with it controls your bot. If it ever leaks, send `/revoke`
   to BotFather and use the new token.

### 2. Configure the business

```bash
cp config.example.json config.json
```

Edit `config.json`: business `name`, the `services` list (each with
`name`, `detail`, and `fee`), `pricing_note`, `hours`, `address`, and
`phone`. `config.json` is git-ignored so real business details and lead
data stay out of version control.

### 3. Run it

```bash
BOT_TOKEN=<token from BotFather> python3 bot.py
```

Requires Python 3.9+. Then open your bot in Telegram and send `/start`.

Optional environment variables:

| Variable      | Default       | Purpose                                  |
|---------------|---------------|------------------------------------------|
| `BOT_TOKEN`   | *(required)*  | BotFather API token                      |
| `CONFIG_PATH` | `config.json` | Path to the business config file         |
| `LEADS_PATH`  | `leads.json`  | Where appointment leads are saved        |

See `.env.example` for a template if you prefer an env file (load it
with your shell or process manager; the bot reads the environment).

### 4. Read your leads

Each appointment request is appended to `leads.json`:

```json
[
  {
    "name": "Jane Doe",
    "phone": "+15125550142",
    "telegram": "jane_doe",
    "at": "2026-12-15 10:30:00"
  }
]
```

Call the customer back to confirm a time. Back this file up — it is
the only copy of your leads, and it contains personal data, so keep it
private and handle it according to your local privacy rules.

## How it works

```
Customer (Telegram)
        │  /start, button taps, name + phone
        ▼
┌──────────────────────────────┐
│ bot.py                       │
│  TelegramClient  ── HTTPS ──▶│──▶ Telegram Bot API (long polling)
│  BusinessBot     (menu,      │
│                   lead flow) │
│  LeadStore       (atomic     │
│                   JSON file) │
└──────────────┬───────────────┘
               ▼
          leads.json  ──▶  business calls the customer back
```

- `TelegramClient` is a thin wrapper over the Bot API
  (`getUpdates`, `sendMessage`, `answerCallbackQuery`) using `urllib`.
  Errors are raised as `TelegramAPIError` with Telegram's own
  description — never with the token in the message.
- `BusinessBot` holds the conversation logic. The client and lead store
  are injected, so the full flow is unit-testable with fakes.
- `LeadStore` owns `leads.json`: load, de-duplicate by phone, atomic
  write via temp file + `os.replace`.
- `main()` long-polls `getUpdates` (30-second timeout), dispatches each
  update, and isolates failures per update so one bad message cannot
  take the bot down.

## Tests

Standard-library `unittest`, with the Telegram API layer mocked — no
network and no token needed:

```bash
python3 -m unittest discover -s tests -v
```

Coverage includes the menu and every callback, the full booking flow,
invalid-phone re-prompts and the retry limit, duplicate-lead detection,
`/cancel` and `/start` mid-booking, corrupted `leads.json` recovery,
atomic writes, and config validation errors. The latest run is saved
in `tests/test-output.txt`.

## Limitations

This is intentionally a small, single-business demo. Before using it
in production, know the boundaries:

- **Long polling, not webhooks** — the bot must keep running on a
  machine with internet access; it is not serverless-friendly and adds
  up to a poll interval of latency after restarts.
- **No authentication or admin UI** — anyone who finds the bot can use
  it (normal for a public business bot), and leads are read by opening
  `leads.json`. There is no dashboard, export, or notification to the
  business when a lead arrives.
- **Single process, in-memory state** — an in-progress booking is lost
  if the bot restarts, and running two copies against one token will
  conflict. Leads are a flat file, not a database: fine for dozens of
  leads a week, not for thousands.
- **Lead capture only** — it requests a callback; it does not check a
  real calendar, book a confirmed slot, take payment, or send
  reminders.
- **Phone validation is format-only** — it checks the number is
  plausible (7–15 digits, optional `+`), not that it is real or
  reachable. No SMS verification.
- **English only** — all customer-facing text is in the code; a second
  language means editing strings or adding an i18n layer.

## Project layout

```
bot.py                  Bot logic, API client, lead store, entry point
config.example.json     Fictional dental-clinic config (copy to config.json)
.env.example            Environment variable template (placeholder only)
tests/test_bot.py       Unit tests (mocked Telegram API, no network)
tests/test-output.txt   Latest test run output
original/               Pre-audit version, kept for reference
```
