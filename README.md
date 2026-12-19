# ClinicBot

AI receptionist for a dental clinic in WhatsApp, Telegram and Instagram: answers questions, books appointments and syncs them to your CRM.

> Demo video: coming soon

## Features

- Answers questions about services, prices and working hours using only the clinic's own data
- Finds free slots and books appointments, no overlaps and no bookings on closed days
- Shows, reschedules and cancels the client's upcoming appointments
- Replies in the client's language: Russian, Kazakh, English
- Introduces itself honestly as the clinic's online assistant, with a short greeting in the client's language
- Passes the chat to a human for complaints, medical questions and urgent cases
- Alerts in one manager chat in Telegram with the channel and a link to the client (WhatsApp, Telegram or Instagram)
- Works in WhatsApp (GREEN-API or the official Meta API), Telegram and Instagram Direct at the same time
- CRM: contact and deal on every booking, deal stage on cancellation, client notes.
  Bitrix24 out of the box, any other CRM through n8n, Make or Zapier

## How it works

```mermaid
flowchart LR
    WA[WhatsApp] --> G[GREEN-API]
    WA --> M[Meta Cloud API]
    TGC[Telegram] --> TB[Bot API]
    IG[Instagram Direct] --> IA[Instagram API]
    G & M & TB & IA -->|webhook| A[FastAPI app]
    A --> L[LLM with tool calling]
    L --> T[Tools]
    T --> D[(SQLite)]
    T --> N[Manager chat in Telegram]
    T --> C[CRM: webhook or Bitrix24]
    A -->|reply| G & M & TB & IA
```

## Security

- The model works with the schedule and the CRM only through tools, and all arguments are checked
  in Python. It cannot book a closed day, double-book a slot or cancel someone else's appointment.
- The tools never take a contact, deal or chat id from the model: the client is always the one whose
  chat the message came from.
- Every webhook is checked: GREEN-API by its token, Meta and Instagram by the `X-Hub-Signature-256`
  signature, Telegram by the secret token header.
- Repeated webhooks are ignored, so a client never gets the same answer twice.
- If the LLM fails, the client gets a polite message and the managers get an alert. If the CRM
  fails or times out, the conversation goes on.
- All secrets are in environment variables, none in the code.

## Stack

Python 3.11+, FastAPI, OpenAI-compatible API (OpenAI, Gemini, Groq), GREEN-API,
WhatsApp Cloud API, Instagram API, Telegram Bot API, Bitrix24 REST, SQLite, pytest, Docker.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Put your `LLM_API_KEY` into `.env` and chat with the bot in the terminal:

```bash
python cli.py
```

## Documentation

- [Setup](docs/SETUP.md): installation, server, manager chat, assistant persona and greeting,
  Docker, tests, project structure, limitations
- [Channels](docs/CHANNELS.md): WhatsApp (GREEN-API and Meta), Telegram, Instagram Direct
- [CRM](docs/CRM.md): Bitrix24 and the webhook for n8n, Make or Zapier
