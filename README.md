# Telegram Business Chatbot

A Telegram chatbot for local businesses (coaching classes, salons, gyms, shops)
that answers customer questions 24x7 and captures leads.

## Features
- Menu buttons: courses/services, fees, timing, address
- Lead capture: free demo / enquiry booking with name + phone number
- Leads saved to `leads.json`
- Hindi / Hinglish / English replies
- No third-party packages — pure Python standard library

## Run it
1. Create a bot with [@BotFather](https://t.me/BotFather) on Telegram and copy the token.
2. Edit `config.json` with your business name, services, fees and timings.
3. Start the bot:

```bash
BOT_TOKEN=your_token_here python3 bot.py
```

Never commit your real bot token to GitHub. `leads.json` is git-ignored
because it contains customer phone numbers.
