# Setup

[← Back to README](../README.md) · [Channels](CHANNELS.md) · [CRM](CRM.md)

- [Installation](#installation)
- [Clinic data](#clinic-data)
- [Running the server](#running-the-server)
- [Manager chat](#manager-chat)
- [Assistant persona and greeting](#assistant-persona-and-greeting)
- [Docker](#docker)
- [Tests](#tests)
- [Project structure](#project-structure)
- [Limitations](#limitations)

## Installation

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `LLM_API_KEY`. For Gemini or Groq also set `LLM_BASE_URL` and `LLM_MODEL`.
`LLM_TEMPERATURE` is 0.3 by default; keep it at 0.3 or lower so the answers stay consistent.

Terminal chat:

```bash
python cli.py
```

## Clinic data

The clinic data is fictional. `data/clinic.json` is the Russian demo clinic "Дентал Плюс",
`data/clinic_en.json` is the same clinic in English. Point `CLINIC_FILE` to the one you need.

The bot answers using only the data from this file: services, prices, working hours, address and FAQ.

## Running the server

```bash
uvicorn app.main:create_app --factory --port 8000
```

Webhooks need a public HTTPS address. For local testing use a tunnel such as ngrok.
Set up only the channels you need: see [Channels](CHANNELS.md).

## Manager chat

New bookings, cancellations and requests for a human are sent to one Telegram chat for the managers.

1. Create a bot with @BotFather and put its token into `TELEGRAM_BOT_TOKEN`.
2. Add the bot to the managers' group and put the group id into `TELEGRAM_CHAT_ID`.

## Assistant persona and greeting

The assistant's role and greeting are set in the `assistant` section of the clinic file,
no code changes needed:

```json
"assistant": {
  "name": "Айгерим",
  "greeting": "Здравствуйте! Вас приветствует стоматологическая клиника «{clinic_name}» 🦷 Я {assistant_name}, онлайн-администратор. ...",
  "greeting_without_name": "Здравствуйте! Вас приветствует стоматологическая клиника «{clinic_name}» 🦷 ...",
  "welcome_back": "С возвращением! Чем могу помочь?",
  "default_language": "ru",
  "tone": "Вежливо, на «Вы», тепло и просто, без канцелярита.",
  "emoji": true,
  "signature": "Ждём Вас в «{clinic_name}»!",
  "fallback": "Извините, сейчас не получается ответить. ...",
  "foreign_contact": "Пожалуйста, отправьте свой контакт кнопкой ниже ...",
  "share_phone_button": "Отправить номер телефона"
}
```

- `{clinic_name}` and `{assistant_name}` are filled in by the code.
  If `name` is empty, `greeting_without_name` is used.
- The greeting is sent by the code, not the model:
  - First message from a new client: if it is only "привет", "здравствуйте", "салем", "hi" and so on,
    the client gets just the greeting and the LLM is not called. If it contains a question, the
    greeting and the model's answer come in one message.
  - A client who comes back after more than 12 hours gets the short `welcome_back` text instead.
  - The greeting is saved to the chat history, so the model knows it has already introduced itself.
- The system prompt is built from the same section:
  - the assistant's role, the booking flow step by step, the confirmation template with the
    `signature`, and the `tone`;
  - emoji are allowed or forbidden by `emoji`;
  - a few short "bad → good" examples.
- The assistant does not call itself a bot unless asked directly. Then it says it is the clinic's
  virtual assistant.
- `fallback` is sent when the LLM fails. `foreign_contact` and `share_phone_button` are the Telegram
  texts for the phone request (see [Telegram for clients](CHANNELS.md#telegram-for-clients)).
- Every key is optional. Missing keys fall back to English defaults.

## Docker

```bash
docker build -t clinicbot .
docker run --env-file .env -p 8000:8000 -v clinicbot-data:/data clinicbot
```

## Tests

```bash
pytest
```

The tests make no network requests: the LLM, the channels and the CRM are replaced with fakes.

## Project structure

```
app/
  main.py              webhook endpoints
  agent.py             conversation loop and system prompt
  tools.py             tools and validation
  clinic.py            clinic data and free slots
  db.py                SQLite
  channels.py          channel detection by chat id
  whatsapp.py          GREEN-API
  meta.py              Meta WhatsApp Cloud API, shared Meta webhook checks
  instagram.py         Instagram Direct
  telegram_channel.py  Telegram for clients
  notifier.py          manager chat alerts
  llm.py               LLM client
  crm/                 CRM providers and booking sync
scripts/
  set_telegram_webhook.py
data/clinic.json
data/clinic_en.json
docs/
cli.py
tests/
```

## Limitations

- One treatment room, appointments can't overlap
- Text messages only
- If a webhook secret is empty, that webhook is accepted without a check. Leave them empty only
  for local testing.
- Channel limits (the 24-hour reply window, Instagram message size) are in
  [Channels](CHANNELS.md#channel-limitations).
