#!/usr/bin/env python3
"""Unit tests for bot.py. Standard library only; the Telegram API layer
is replaced with a recording fake, so no network and no token are needed.

Run from the project root:  python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bot as bot_module
from bot import (
    BusinessBot,
    ConfigError,
    LeadStore,
    TelegramAPIError,
    load_config,
    normalize_phone,
    validate_config,
)

CONFIG = {
    "name": "Brightpath Dental Studio",
    "services": [
        {"name": "New Patient Exam & Cleaning", "detail": "Exam and cleaning", "fee": "$129"},
        {"name": "Teeth Whitening", "detail": "60 minutes", "fee": "$299"},
    ],
    "pricing_note": "Most PPO insurance plans accepted.",
    "hours": "Mon-Fri 8:00 AM - 6:00 PM",
    "address": "1200 Congress Avenue, Austin, TX 78701",
    "phone": "+1 (512) 555-0142",
}


class FakeClient:
    """Records API calls instead of hitting the network."""

    def __init__(self, fail_methods=()):
        self.calls = []
        self.fail_methods = set(fail_methods)

    def call(self, method, **params):
        self.calls.append((method, params))
        if method in self.fail_methods:
            raise TelegramAPIError(f"simulated failure: {method}")
        return {"ok": True, "result": []}

    def sent_texts(self):
        return [p["text"] for m, p in self.calls if m == "sendMessage"]

    def last_text(self):
        return self.sent_texts()[-1]


def message(text, chat_id=1, username="jane_doe"):
    return {"chat": {"id": chat_id}, "text": text, "from": {"username": username}}


def callback(data, chat_id=1):
    return {"id": "cb-1", "data": data, "message": {"chat": {"id": chat_id}}}


class BotTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.leads_path = Path(self.tmp.name) / "leads.json"
        self.client = FakeClient()
        self.bot = BusinessBot(CONFIG, self.client, LeadStore(self.leads_path))

    def tearDown(self):
        self.tmp.cleanup()

    def book(self, name="Jane Doe", phone="+1 512 555 0142", chat_id=1):
        self.bot.handle_callback(callback("book", chat_id))
        self.bot.handle_message(message(name, chat_id))
        self.bot.handle_message(message(phone, chat_id))


class TestMenuAndCallbacks(BotTestCase):
    def test_start_shows_welcome_and_menu(self):
        self.bot.handle_message(message("/start"))
        self.assertIn("Brightpath Dental Studio", self.client.last_text())
        markup = self.client.calls[-1][1]["reply_markup"]
        self.assertIn("inline_keyboard", markup)

    def test_services_callback_lists_services(self):
        self.bot.handle_callback(callback("services"))
        self.assertIn("Teeth Whitening", self.client.last_text())

    def test_pricing_callback_shows_fees_and_note(self):
        self.bot.handle_callback(callback("pricing"))
        self.assertIn("$129", self.client.last_text())
        self.assertIn("PPO", self.client.last_text())

    def test_hours_and_contact_callbacks(self):
        self.bot.handle_callback(callback("hours"))
        self.assertIn("8:00 AM", self.client.last_text())
        self.bot.handle_callback(callback("contact"))
        self.assertIn("Congress Avenue", self.client.last_text())
        self.assertIn("555-0142", self.client.last_text())

    def test_unknown_callback_replies_with_menu(self):
        self.bot.handle_callback(callback("does-not-exist"))
        self.assertIn("no longer available", self.client.last_text())

    def test_callback_without_message_is_ignored(self):
        self.bot.handle_callback({"id": "x", "data": "pricing"})  # must not raise
        self.assertEqual(self.client.sent_texts(), [])

    def test_unknown_text_gets_menu(self):
        self.bot.handle_message(message("hello there"))
        self.assertIn("choose an option", self.client.last_text())

    def test_non_text_message_gets_menu(self):
        self.bot.handle_message({"chat": {"id": 1}, "from": {}})
        self.assertIn("choose an option", self.client.last_text())

    def test_send_failure_does_not_raise(self):
        self.bot.client = FakeClient(fail_methods={"sendMessage"})
        self.bot.handle_message(message("/start"))  # must not raise


class TestLeadFlow(BotTestCase):
    def test_happy_path_saves_lead(self):
        self.book()
        leads = json.loads(self.leads_path.read_text())
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["name"], "Jane Doe")
        self.assertEqual(leads[0]["phone"], "+15125550142")
        self.assertEqual(leads[0]["telegram"], "jane_doe")
        self.assertIn("Thank you", self.client.last_text())

    def test_invalid_phone_is_reprompted_not_saved(self):
        self.book(phone="hello not a phone")
        self.assertFalse(self.leads_path.exists())
        self.assertIn("valid phone number", self.client.last_text())
        # Still in the flow: a valid number now completes the booking.
        self.bot.handle_message(message("512-555-0142"))
        leads = json.loads(self.leads_path.read_text())
        self.assertEqual(leads[0]["phone"], "5125550142")

    def test_too_many_invalid_phones_ends_flow(self):
        self.bot.handle_callback(callback("book"))
        self.bot.handle_message(message("Jane Doe"))
        for _ in range(3):
            self.bot.handle_message(message("nope"))
        self.assertNotIn(1, self.bot.pending)
        self.assertFalse(self.leads_path.exists())

    def test_duplicate_phone_is_not_saved_twice(self):
        self.book()
        self.book(name="Jane Again", phone="+1 (512) 555-0142")
        leads = json.loads(self.leads_path.read_text())
        self.assertEqual(len(leads), 1)
        self.assertIn("already have a request", self.client.last_text())

    def test_cancel_mid_booking(self):
        self.bot.handle_callback(callback("book"))
        self.bot.handle_message(message("/cancel"))
        self.assertNotIn(1, self.bot.pending)
        self.assertIn("cancelled", self.client.last_text())

    def test_start_mid_booking_resets_instead_of_saving_as_name(self):
        self.bot.handle_callback(callback("book"))
        self.bot.handle_message(message("/start"))
        self.assertNotIn(1, self.bot.pending)
        self.assertFalse(self.leads_path.exists())

    def test_overlong_name_is_reprompted(self):
        self.bot.handle_callback(callback("book"))
        self.bot.handle_message(message("x" * 200))
        self.assertIn("full name", self.client.last_text())
        self.assertEqual(self.bot.pending[1]["step"], "name")


class TestPhoneValidation(unittest.TestCase):
    def test_accepts_common_formats(self):
        self.assertEqual(normalize_phone("+1 512 555 0142"), "+15125550142")
        self.assertEqual(normalize_phone("(512) 555-0142"), "5125550142")
        self.assertEqual(normalize_phone("512.555.0142"), "5125550142")

    def test_rejects_garbage(self):
        for bad in ["hello", "", "123", "+1-800-FLOWERS", "1" * 16, None]:
            self.assertIsNone(normalize_phone(bad), bad)


class TestLeadStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "leads.json"
        self.store = LeadStore(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_corrupted_file_is_quarantined_not_fatal(self):
        self.path.write_text("{broken json", encoding="utf-8")
        self.assertTrue(self.store.add("Jane Doe", "+15125550142"))
        backups = list(Path(self.tmp.name).glob("leads.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), "{broken json")
        self.assertEqual(len(json.loads(self.path.read_text())), 1)

    def test_non_list_json_is_treated_as_empty(self):
        self.path.write_text('{"not": "a list"}', encoding="utf-8")
        self.assertTrue(self.store.add("Jane Doe", "+15125550142"))
        self.assertEqual(len(json.loads(self.path.read_text())), 1)

    def test_write_is_atomic_no_tmp_left_behind(self):
        self.store.add("Jane Doe", "+15125550142")
        self.assertFalse(Path(str(self.path) + ".tmp").exists())


class TestConfig(unittest.TestCase):
    def test_example_config_is_valid(self):
        example = Path(__file__).resolve().parent.parent / "config.example.json"
        config = load_config(example)
        self.assertEqual(config["name"], "Brightpath Dental Studio")

    def test_missing_field_names_the_field(self):
        bad = {k: v for k, v in CONFIG.items() if k != "pricing_note"}
        with self.assertRaises(ConfigError) as ctx:
            validate_config(bad)
        self.assertIn("pricing_note", str(ctx.exception))

    def test_service_missing_fee_is_rejected(self):
        bad = json.loads(json.dumps(CONFIG))
        del bad["services"][0]["fee"]
        with self.assertRaises(ConfigError) as ctx:
            validate_config(bad)
        self.assertIn("fee", str(ctx.exception))

    def test_missing_file_gives_clear_error(self):
        with self.assertRaises(ConfigError) as ctx:
            load_config("/nonexistent/config.json")
        self.assertIn("config.example.json", str(ctx.exception))

    def test_invalid_json_gives_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{nope", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)


class TestClient(unittest.TestCase):
    def test_empty_token_rejected(self):
        with self.assertRaises(ValueError):
            bot_module.TelegramClient("")


if __name__ == "__main__":
    unittest.main()
