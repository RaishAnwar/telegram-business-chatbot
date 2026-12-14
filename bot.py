#!/usr/bin/env python3
"""Telegram chatbot for a local service business (concept demo).

Answers common questions from inline buttons (services, pricing, hours,
location) and captures appointment-request leads (name + phone) into a
local JSON file. Standard library only -- no third-party packages.

Setup:
    1. Create a bot with @BotFather on Telegram and copy its token.
    2. cp config.example.json config.json   # then edit for the business
    3. BOT_TOKEN=<token from BotFather> python3 bot.py

The token is read from the BOT_TOKEN environment variable only; it is
never stored in code or config. Leads are saved to leads.json next to
this file (override with the LEADS_PATH environment variable).
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent

REQUIRED_CONFIG_FIELDS = ("name", "services", "pricing_note", "hours", "address", "phone")
REQUIRED_SERVICE_FIELDS = ("name", "detail", "fee")
MAX_NAME_LENGTH = 80
MAX_PHONE_ATTEMPTS = 3


class ConfigError(ValueError):
    """Raised when config.json is missing or invalid, with a clear message."""


class TelegramAPIError(RuntimeError):
    """Raised when a Telegram Bot API call fails (network or API error)."""


# --------------------------------------------------------------------------
# Config loading / validation
# --------------------------------------------------------------------------

def validate_config(config):
    """Return the config unchanged, or raise ConfigError naming the problem."""
    if not isinstance(config, dict):
        raise ConfigError("Config must be a JSON object (a set of key/value pairs).")
    missing = [f for f in REQUIRED_CONFIG_FIELDS if not config.get(f)]
    if missing:
        raise ConfigError(
            "Config is missing required field(s): " + ", ".join(missing)
            + ". Compare your config.json with config.example.json."
        )
    services = config["services"]
    if not isinstance(services, list) or not services:
        raise ConfigError("Config field 'services' must be a non-empty list.")
    for i, service in enumerate(services):
        if not isinstance(service, dict):
            raise ConfigError(f"services[{i}] must be an object with name, detail and fee.")
        bad = [f for f in REQUIRED_SERVICE_FIELDS if not service.get(f)]
        if bad:
            raise ConfigError(f"services[{i}] is missing field(s): " + ", ".join(bad) + ".")
    return config


def load_config(path):
    """Load and validate the JSON config at *path*."""
    path = Path(path)
    if not path.exists():
        raise ConfigError(
            f"Config file not found: {path}. "
            "Copy config.example.json to config.json and edit it for the business."
        )
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Config file {path} is not valid JSON: {exc}") from exc
    return validate_config(config)


# --------------------------------------------------------------------------
# Phone validation
# --------------------------------------------------------------------------

def normalize_phone(text):
    """Return a normalized phone number, or None if *text* is not plausible.

    Accepts an optional leading +, spaces, dashes, dots and parentheses.
    The digit count must be 7-15 (the E.164 range); letters are rejected.
    """
    if not text:
        return None
    cleaned = re.sub(r"[\s\-().]", "", text.strip())
    if not re.fullmatch(r"\+?\d{7,15}", cleaned):
        return None
    return cleaned


# --------------------------------------------------------------------------
# Lead storage (atomic writes, corruption-tolerant, de-duplicated)
# --------------------------------------------------------------------------

class LeadStore:
    """JSON-file lead store.

    - Writes are atomic (temp file + os.replace), so a crash mid-write
      cannot truncate the existing leads.
    - A corrupted leads file is quarantined to leads.json.corrupt-<time>
      instead of crashing the bot or silently discarding data.
    - Duplicate phone numbers are detected and not saved twice.
    """

    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        if not self.path.exists():
            return []
        try:
            leads = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            backup = self.path.with_name(
                f"{self.path.name}.corrupt-{time.strftime('%Y%m%d%H%M%S')}"
            )
            self.path.replace(backup)
            print(f"Warning: {self.path.name} was corrupted; moved to {backup.name}.",
                  file=sys.stderr)
            return []
        return leads if isinstance(leads, list) else []

    def _write(self, leads):
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(leads, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def add(self, name, phone, username=""):
        """Save a lead. Return True if saved, False if the phone is a duplicate."""
        leads = self.load()
        if any(lead.get("phone") == phone for lead in leads if isinstance(lead, dict)):
            return False
        leads.append({
            "name": name,
            "phone": phone,
            "telegram": username,
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        self._write(leads)
        return True


# --------------------------------------------------------------------------
# Telegram API client (thin wrapper; mockable in tests)
# --------------------------------------------------------------------------

class TelegramClient:
    def __init__(self, token, timeout=35):
        if not token:
            raise ValueError("A bot token is required (set the BOT_TOKEN environment variable).")
        self._api = f"https://api.telegram.org/bot{token}"
        self._timeout = timeout

    def call(self, method, **params):
        data = urllib.parse.urlencode(
            {k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
             for k, v in params.items()}
        ).encode()
        request = urllib.request.Request(f"{self._api}/{method}", data=data)
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                result = json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            # Telegram returns a JSON body describing the error; surface it
            # without ever including the token or request URL.
            detail = ""
            try:
                detail = json.loads(exc.read().decode()).get("description", "")
            except Exception:
                pass
            raise TelegramAPIError(
                f"Telegram API {method} failed (HTTP {exc.code})"
                + (f": {detail}" if detail else "")
            ) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise TelegramAPIError(f"Telegram API {method} failed: {exc}") from exc
        if not result.get("ok", False):
            raise TelegramAPIError(
                f"Telegram API {method} failed: {result.get('description', 'unknown error')}"
            )
        return result


# --------------------------------------------------------------------------
# Bot behaviour
# --------------------------------------------------------------------------

def menu_keyboard():
    return {
        "inline_keyboard": [
            [{"text": "Services", "callback_data": "services"}],
            [{"text": "Pricing", "callback_data": "pricing"},
             {"text": "Opening Hours", "callback_data": "hours"}],
            [{"text": "Book an Appointment", "callback_data": "book"}],
            [{"text": "Location & Contact", "callback_data": "contact"}],
        ]
    }


class BusinessBot:
    """Button-menu FAQ + lead capture. Client and lead store are injected,
    so the whole conversation can be unit-tested with fakes (no network)."""

    def __init__(self, config, client, lead_store):
        self.config = validate_config(config)
        self.client = client
        self.lead_store = lead_store
        # chat_id -> {"step": "name"|"phone", "name": str, "attempts": int}
        self.pending = {}

    # -- helpers -----------------------------------------------------------
    def send(self, chat_id, text, keyboard=None):
        params = {"chat_id": chat_id, "text": text}
        if keyboard:
            params["reply_markup"] = keyboard
        try:
            self.client.call("sendMessage", **params)
        except TelegramAPIError as exc:
            # One failed send (e.g. user blocked the bot) must not kill
            # update processing for everyone else.
            print(f"Warning: could not message chat {chat_id}: {exc}", file=sys.stderr)

    def send_menu(self, chat_id, text=None):
        self.send(
            chat_id,
            text or f"Welcome to {self.config['name']}. "
                    "Choose an option below:",
            menu_keyboard(),
        )

    # -- inline-button callbacks -------------------------------------------
    def handle_callback(self, callback):
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        if chat_id is None:
            return  # e.g. inline-mode callback with no chat; nothing to reply to
        try:
            self.client.call("answerCallbackQuery", callback_query_id=callback.get("id", ""))
        except TelegramAPIError as exc:
            print(f"Warning: answerCallbackQuery failed: {exc}", file=sys.stderr)

        data = callback.get("data", "")
        config = self.config
        if data == "services":
            lines = "\n".join(f"- {s['name']} — {s['detail']}" for s in config["services"])
            self.send(chat_id, f"Services at {config['name']}:\n\n{lines}", menu_keyboard())
        elif data == "pricing":
            lines = "\n".join(f"- {s['name']}: {s['fee']}" for s in config["services"])
            self.send(chat_id, f"Pricing:\n\n{lines}\n\n{config['pricing_note']}",
                      menu_keyboard())
        elif data == "hours":
            self.send(chat_id, f"Opening hours: {config['hours']}", menu_keyboard())
        elif data == "contact":
            self.send(chat_id, f"{config['address']}\nPhone: {config['phone']}",
                      menu_keyboard())
        elif data == "book":
            self.pending[chat_id] = {"step": "name", "attempts": 0}
            self.send(chat_id,
                      "To request an appointment, please type your full name "
                      "(or send /cancel to stop):")
        else:
            self.send_menu(chat_id, "Sorry, that option is no longer available. "
                                    "Please choose from the menu:")

    # -- text messages -------------------------------------------------------
    def handle_message(self, message):
        chat_id = (message.get("chat") or {}).get("id")
        if chat_id is None:
            return
        text = (message.get("text") or "").strip()
        username = (message.get("from") or {}).get("username", "")

        # Commands always win, even mid-booking, so users are never trapped
        # in the lead flow (and "/start" is never saved as someone's name).
        if text.startswith("/cancel"):
            self.pending.pop(chat_id, None)
            self.send_menu(chat_id, "No problem — booking cancelled. "
                                    "Choose an option below:")
            return
        if text.startswith("/start") or text.startswith("/menu"):
            self.pending.pop(chat_id, None)
            self.send_menu(
                chat_id,
                f"Hello, and welcome to {self.config['name']}.\n"
                "I can share our services, pricing and opening hours, "
                "or take an appointment request:",
            )
            return

        state = self.pending.get(chat_id)
        if state:
            if state["step"] == "name":
                self._handle_name(chat_id, state, text)
            else:
                self._handle_phone(chat_id, state, text, username)
            return

        self.send_menu(chat_id, "I didn't quite catch that. "
                                "Please choose an option below:")

    def _handle_name(self, chat_id, state, text):
        if not text or len(text) > MAX_NAME_LENGTH:
            self.send(chat_id, "Please type your full name "
                               f"(up to {MAX_NAME_LENGTH} characters), or send /cancel:")
            return
        state["name"] = text
        state["step"] = "phone"
        state["attempts"] = 0
        self.send(chat_id,
                  f"Thanks, {text}. What is the best phone number to reach you on? "
                  "Include the country code if you are outside the US "
                  "(for example +1 512 555 0142):")

    def _handle_phone(self, chat_id, state, text, username):
        phone = normalize_phone(text)
        if phone is None:
            state["attempts"] += 1
            if state["attempts"] >= MAX_PHONE_ATTEMPTS:
                self.pending.pop(chat_id, None)
                self.send_menu(
                    chat_id,
                    "That number doesn't look valid, so I haven't saved anything. "
                    f"You can call us at {self.config['phone']} instead, "
                    "or choose an option below:",
                )
            else:
                self.send(chat_id,
                          "That doesn't look like a valid phone number. "
                          "Please try again using digits only, for example "
                          "+1 512 555 0142 (or send /cancel):")
            return

        self.pending.pop(chat_id, None)
        try:
            saved = self.lead_store.add(state["name"], phone, username)
        except OSError as exc:
            print(f"Warning: could not save lead: {exc}", file=sys.stderr)
            self.send_menu(
                chat_id,
                "Sorry, something went wrong saving your request. "
                f"Please call us at {self.config['phone']} and we'll help right away.",
            )
            return
        if saved:
            self.send_menu(
                chat_id,
                f"Thank you, {state['name']}. Your appointment request is in — "
                f"the {self.config['name']} team will call {phone} to confirm a time.",
            )
        else:
            self.send_menu(
                chat_id,
                f"Thanks, {state['name']} — we already have a request for {phone}, "
                "so there's no need to submit it again. We'll be in touch shortly.",
            )

    # -- update dispatch -----------------------------------------------------
    def handle_update(self, update):
        if "callback_query" in update:
            self.handle_callback(update["callback_query"])
        elif "message" in update:
            self.handle_message(update["message"])


# --------------------------------------------------------------------------
# Entry point (long polling)
# --------------------------------------------------------------------------

def main():
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "BOT_TOKEN is not set. Create a bot with @BotFather on Telegram, "
            "then run:  BOT_TOKEN=<your token> python3 bot.py"
        )
    config_path = os.environ.get("CONFIG_PATH", str(HERE / "config.json"))
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        raise SystemExit(f"Configuration error: {exc}") from exc

    bot = BusinessBot(
        config,
        TelegramClient(token),
        LeadStore(os.environ.get("LEADS_PATH", str(HERE / "leads.json"))),
    )
    print(f"{config['name']} bot is running. Press Ctrl+C to stop.")
    offset = 0
    while True:
        try:
            result = bot.client.call("getUpdates", offset=offset, timeout=30)
        except TelegramAPIError as exc:
            print(f"Warning: {exc} Retrying in 3 seconds...", file=sys.stderr)
            time.sleep(3)
            continue
        except KeyboardInterrupt:
            break
        for update in result.get("result", []):
            offset = update["update_id"] + 1
            try:
                bot.handle_update(update)
            except Exception as exc:  # one bad update must not stop the bot
                print(f"Warning: failed to handle update "
                      f"{update.get('update_id')}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
