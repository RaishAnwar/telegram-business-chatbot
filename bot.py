#!/usr/bin/env python3
"""Local-business Telegram chatbot demo (coaching / salon / shop).

No third-party packages needed. Set BOT_TOKEN from BotFather, then run:
    BOT_TOKEN=123456:ABC... python3 bot.py

Edit config.json to change business name, courses/services, fees and timings.
Leads (demo-booking requests) are saved to leads.json next to this file.
"""
import json
import os
import time
import urllib.request
import urllib.parse
from pathlib import Path

HERE = Path(__file__).parent
CONFIG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API = f"https://api.telegram.org/bot{TOKEN}"

# chat_id -> {"step": "name"|"phone", "name": str}
PENDING = {}


def call(method, **params):
    data = urllib.parse.urlencode(
        {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in params.items()}
    ).encode()
    req = urllib.request.Request(f"{API}/{method}", data=data)
    with urllib.request.urlopen(req, timeout=35) as resp:
        return json.loads(resp.read().decode())


def menu_keyboard():
    return {
        "inline_keyboard": [
            [{"text": "📚 Courses / Services", "callback_data": "courses"}],
            [{"text": "💰 Fees", "callback_data": "fees"},
             {"text": "🕐 Timing", "callback_data": "timing"}],
            [{"text": "🎯 Free Demo Book Karo", "callback_data": "demo"}],
            [{"text": "📍 Address / Contact", "callback_data": "contact"}],
        ]
    }


def send(chat_id, text, keyboard=None):
    params = {"chat_id": chat_id, "text": text}
    if keyboard:
        params["reply_markup"] = keyboard
    call("sendMessage", **params)


def handle_callback(cb):
    chat_id = cb["message"]["chat"]["id"]
    data = cb.get("data", "")
    call("answerCallbackQuery", callback_query_id=cb["id"])
    b = CONFIG
    if data == "courses":
        lines = "\n".join(f"• {c['name']} — {c['detail']}" for c in b["courses"])
        send(chat_id, f"📚 {b['name']} me ye courses/services hain:\n\n{lines}", menu_keyboard())
    elif data == "fees":
        lines = "\n".join(f"• {c['name']}: {c['fee']}" for c in b["courses"])
        send(chat_id, f"💰 Fees:\n\n{lines}\n\n{b['fee_note']}", menu_keyboard())
    elif data == "timing":
        send(chat_id, f"🕐 Timing: {b['timing']}", menu_keyboard())
    elif data == "contact":
        send(chat_id, f"📍 {b['address']}\n📞 {b['phone']}", menu_keyboard())
    elif data == "demo":
        PENDING[chat_id] = {"step": "name"}
        send(chat_id, "🎯 Free demo ke liye apna naam likho:")


def save_lead(name, phone, username):
    path = HERE / "leads.json"
    leads = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    leads.append({"name": name, "phone": phone, "telegram": username,
                  "at": time.strftime("%Y-%m-%d %H:%M:%S")})
    path.write_text(json.dumps(leads, ensure_ascii=False, indent=2), encoding="utf-8")


def handle_message(msg):
    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()
    username = msg.get("from", {}).get("username", "")

    if chat_id in PENDING:
        state = PENDING[chat_id]
        if state["step"] == "name" and text:
            state["name"] = text
            state["step"] = "phone"
            send(chat_id, "Ab apna mobile number likho (demo confirm karne ke liye):")
            return
        if state["step"] == "phone" and text:
            save_lead(state["name"], text, username)
            del PENDING[chat_id]
            send(chat_id,
                 f"✅ Dhanyavaad {state['name']}! Aapka free demo request mil gaya hai. "
                 f"{CONFIG['name']} ki team jald call karegi.",
                 menu_keyboard())
            return

    if text.startswith("/start") or text.startswith("/menu"):
        send(chat_id,
             f"Namaste! 🙏 {CONFIG['name']} me aapka swagat hai.\n"
             "Neeche se choose karo — courses, fees, timing ya free demo:",
             menu_keyboard())
    else:
        send(chat_id, "Samajh nahi aaya 😊 Neeche wale button se choose karo:", menu_keyboard())


def main():
    if not TOKEN:
        raise SystemExit("BOT_TOKEN set karo pehle (BotFather se milega).")
    print("Bot chal raha hai... band karne ke liye Ctrl+C")
    offset = 0
    while True:
        try:
            result = call("getUpdates", offset=offset, timeout=30)
            for update in result.get("result", []):
                offset = update["update_id"] + 1
                if "callback_query" in update:
                    handle_callback(update["callback_query"])
                elif "message" in update:
                    handle_message(update["message"])
        except KeyboardInterrupt:
            break
        except Exception as exc:  # keep the demo alive on network hiccups
            print("Error:", exc)
            time.sleep(3)


if __name__ == "__main__":
    main()
