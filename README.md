# ClinicBot

WhatsApp bot for a dental clinic. Answers questions about services, prices and working hours,
books and cancels appointments. New bookings, cancellations and requests for a human are sent
to the staff Telegram group.

Works with two WhatsApp providers:

- GREEN-API, connects to a regular WhatsApp account by QR code
- WhatsApp Business Cloud API from Meta, the official API

Both can be enabled at the same time. The reply goes back through the provider the message came from.

The clinic data in `data/clinic.json` is fictional.

## Features

- Answers using only the data from `data/clinic.json`
- Finds free slots and books appointments, no overlaps and no bookings on closed days
- Shows and cancels the client's upcoming appointments
- Replies in the client's language
- Passes the chat to a human for complaints, medical questions and urgent cases
- Telegram alerts for the staff

## How it works

```mermaid
flowchart LR
    P[Patient in WhatsApp] -->|message| W[GREEN-API or Meta Cloud API]
    W -->|webhook| A[FastAPI app]
    A --> L[LLM with tool calling]
    L --> T[Tools]
    T --> D[(SQLite)]
    T --> TG[Telegram group]
    A -->|reply| W --> P
```

The model works with the schedule only through tools. All arguments are checked in Python:
date range, free slot, name format, and a client can cancel only their own bookings.

GREEN-API webhooks are checked against `GREENAPI_WEBHOOK_TOKEN`, Meta webhooks against the
`X-Hub-Signature-256` signature made with `META_APP_SECRET`. Repeated message ids are ignored,
and replies are generated in a background task. If the LLM fails, the client gets a fallback
message and the staff gets an alert.

## Stack

Python 3.11+, FastAPI, OpenAI-compatible API (OpenAI, Gemini, Groq), GREEN-API,
WhatsApp Cloud API, SQLite, Telegram Bot API, pytest, Docker.

## Running

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `LLM_API_KEY`. For Gemini or Groq also set `LLM_BASE_URL` and `LLM_MODEL`.

Terminal chat:

```bash
python cli.py
```

Server:

```bash
uvicorn app.main:create_app --factory --port 8000
```

The server needs a public HTTPS address for webhooks. For local testing use a tunnel such as ngrok.

### GREEN-API

1. Create an instance at console.green-api.com and scan the QR code with WhatsApp.
2. Put `GREENAPI_INSTANCE_ID` and `GREENAPI_TOKEN` into `.env`.
3. In the instance settings set the webhook URL to `https://<your-domain>/webhook/greenapi`,
   enable incoming messages, and set `webhookUrlToken` to the same value as `GREENAPI_WEBHOOK_TOKEN`.

### Meta WhatsApp Cloud API

1. Create an app of type Business at developers.facebook.com and add the WhatsApp product.
2. From WhatsApp > API Setup copy the phone number id into `META_PHONE_NUMBER_ID`.
3. Create a permanent token for a system user in Business Settings with the
   `whatsapp_business_messaging` permission and put it into `META_ACCESS_TOKEN`.
   The temporary token from API Setup expires in 24 hours.
4. From App Settings > Basic copy the app secret into `META_APP_SECRET`.
5. Choose any string for `META_VERIFY_TOKEN`.
6. In WhatsApp > Configuration set the callback URL to `https://<your-domain>/webhook/meta`,
   the verify token to `META_VERIFY_TOKEN`, and subscribe to the `messages` field.

### Docker

```bash
docker build -t clinicbot .
docker run --env-file .env -p 8000:8000 -v clinicbot-data:/data clinicbot
```

### Tests

```bash
pytest
```

## Structure

```
app/
  main.py       webhook endpoints
  agent.py      conversation loop and system prompt
  tools.py      tools and validation
  clinic.py     clinic data and free slots
  db.py         SQLite
  whatsapp.py   GREEN-API
  meta.py       Meta WhatsApp Cloud API
  notifier.py   Telegram
  llm.py        LLM client
data/clinic.json
cli.py
tests/
```

## Limitations

- One treatment room, appointments can't overlap
- Text messages only
- With the Meta WhatsApp API and Instagram the bot can reply only within 24 hours after the client's
  last message. It always answers incoming messages, so this matters only for messages sent later,
  such as reminders.
- Instagram messages are limited to 1000 bytes in UTF-8, so longer replies are sent as several messages.
- If `GREENAPI_WEBHOOK_TOKEN` or `META_APP_SECRET` is empty, webhooks are accepted without a check.
  Leave them empty only for local testing.
