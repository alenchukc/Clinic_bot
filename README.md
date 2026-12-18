# ClinicBot

WhatsApp bot for a dental clinic. Answers questions about services, prices and working hours,
books and cancels appointments. New bookings, cancellations and requests for a human are sent
to the staff Telegram group.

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
    P[Patient in WhatsApp] -->|message| G[GREEN-API]
    G -->|webhook| A[FastAPI app]
    A --> L[LLM with tool calling]
    L --> T[Tools]
    T --> D[(SQLite)]
    T --> TG[Telegram group]
    A -->|reply| G --> P
```

The model works with the schedule only through tools. All arguments are checked in Python:
date range, free slot, name format, and a client can cancel only their own bookings.

Webhooks are checked against `GREENAPI_WEBHOOK_TOKEN`, repeated `idMessage` values are ignored,
and replies are generated in a background task. If the LLM fails, the client gets a fallback
message and the staff gets an alert.

## Stack

Python 3.11+, FastAPI, OpenAI-compatible API (OpenAI, Gemini, Groq), GREEN-API, SQLite,
Telegram Bot API, pytest, Docker.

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

In the GREEN-API console set the webhook URL to `https://<your-domain>/webhook/greenapi`
and `webhookUrlToken` to the same value as `GREENAPI_WEBHOOK_TOKEN`.

Docker:

```bash
docker build -t clinicbot .
docker run --env-file .env -p 8000:8000 -v clinicbot-data:/data clinicbot
```

Tests:

```bash
pytest
```

## Structure

```
app/
  main.py       webhook endpoint
  agent.py      conversation loop and system prompt
  tools.py      tools and validation
  clinic.py     clinic data and free slots
  db.py         SQLite
  whatsapp.py   GREEN-API
  notifier.py   Telegram
  llm.py        LLM client
data/clinic.json
cli.py
tests/
```

## Limitations

- One treatment room, appointments can't overlap
- Text messages only
