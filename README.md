# ClinicBot

Chat bot for a dental clinic. Answers questions about services, prices and working hours,
books and cancels appointments, and syncs bookings to a CRM. New bookings, cancellations and
requests for a human are sent to one Telegram chat for the managers.

The clinic data is fictional. `data/clinic.json` is the Russian demo clinic "Дентал Плюс",
`data/clinic_en.json` is the same clinic in English. Point `CLINIC_FILE` to the one you need.

## Channels

| Channel | API | Webhook |
|---|---|---|
| WhatsApp | GREEN-API, a regular WhatsApp account connected by QR code | `POST /webhook/greenapi` |
| WhatsApp | WhatsApp Business Cloud API from Meta | `GET/POST /webhook/meta` |
| Telegram | Telegram Bot API | `POST /webhook/telegram` |
| Instagram Direct | Instagram API with Instagram Login | `GET/POST /webhook/instagram` |

All channels can work at the same time. The reply goes back through the channel the message came from.
Chat ids keep the channel: WhatsApp ids stay as they are, Telegram ones start with `tg:`,
Instagram ones with `ig:`.

## Features

- Answers using only the data from `data/clinic.json`
- Finds free slots and books appointments, no overlaps and no bookings on closed days
- Shows and cancels the client's upcoming appointments
- Replies in the client's language
- Passes the chat to a human for complaints, medical questions and urgent cases
- Alerts in one manager chat with the channel and the client's contact
- CRM: contact and deal on every booking, deal stage on cancellation, client notes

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

The model works with the schedule and the CRM only through tools, and all arguments are checked
in Python. The tools never take a contact, deal or chat id from the model: the client is always the
one whose chat the message came from. The code itself, not the model, creates the CRM contact and
deal after a booking and moves the deal after a cancellation.

Every webhook is checked: GREEN-API by `GREENAPI_WEBHOOK_TOKEN`, Meta and Instagram by the
`X-Hub-Signature-256` signature, Telegram by the `X-Telegram-Bot-Api-Secret-Token` header.
Repeated message ids are ignored, and replies are generated in a background task. If the LLM fails,
the client gets a fallback message and the managers get an alert. If the CRM fails or times out,
the error is logged and the conversation goes on.

## Stack

Python 3.11+, FastAPI, OpenAI-compatible API (OpenAI, Gemini, Groq), GREEN-API,
WhatsApp Cloud API, Instagram API, Telegram Bot API, Bitrix24 REST, SQLite, pytest, Docker.

## Running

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

Server:

```bash
uvicorn app.main:create_app --factory --port 8000
```

Webhooks need a public HTTPS address. For local testing use a tunnel such as ngrok.
Set up only the channels you need.

### Manager chat

1. Create a bot with @BotFather and put its token into `TELEGRAM_BOT_TOKEN`.
2. Add the bot to the managers' group and put the group id into `TELEGRAM_CHAT_ID`.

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

### Telegram for clients

1. Use the manager bot or create a separate one for clients and put its token into
   `TELEGRAM_CLIENT_BOT_TOKEN`. If it is empty, `TELEGRAM_BOT_TOKEN` is used for both.
2. Put a random string into `TELEGRAM_WEBHOOK_SECRET` (only `A-Z a-z 0-9 _ -`).
3. Register the webhook:

   ```bash
   python -m scripts.set_telegram_webhook https://<your-domain>/webhook/telegram
   ```

`/start` gets the same greeting as the first message in any channel, without calling the LLM.
Telegram does not give the client's phone, so the bot asks for it before
booking and shows a "Share phone number" button. A shared contact is accepted only if it is the
sender's own.

### Instagram Direct

1. Switch the Instagram account to a professional one (Business or Creator).
2. Create an app at developers.facebook.com and add Instagram > API setup with Instagram login.
3. Connect the account and request the `instagram_business_basic` and
   `instagram_business_manage_messages` permissions.
4. Generate an access token for the account and put it into `INSTAGRAM_ACCESS_TOKEN`,
   and the account id into `INSTAGRAM_ACCOUNT_ID`.
5. Copy the Instagram app secret into `INSTAGRAM_APP_SECRET` and choose any `INSTAGRAM_VERIFY_TOKEN`.
6. In the webhook settings set the callback URL to `https://<your-domain>/webhook/instagram`,
   the verify token to `INSTAGRAM_VERIFY_TOKEN`, and subscribe to `messages`.

The bot asks Instagram clients for their phone before booking.

### CRM

Choose the provider with `CRM_PROVIDER`:

- `none` (default): no CRM.
- `webhook`: every event is sent as JSON to `CRM_WEBHOOK_URL`. Use it to connect any CRM through
  n8n, Make or Zapier.
- `bitrix24`: contacts, deals and comments in Bitrix24.

Webhook events: `booking_created`, `booking_cancelled`, `handoff`, `note_added`, `contact_updated`.
The body looks like `{"event": "...", "sent_at": "...", "data": {"client": {...}, ...}}`.
If `CRM_WEBHOOK_SECRET` is set, the `X-ClinicBot-Signature` header holds `sha256=<HMAC-SHA256 of the body>`.

### Bitrix24

1. In Bitrix24 open Developer resources > Other > Inbound webhook.
2. Give it the `crm` permission and copy the URL, for example
   `https://<portal>.bitrix24.ru/rest/1/<code>/`, into `CRM_BITRIX24_WEBHOOK_URL`.
3. Set `CRM_PROVIDER=bitrix24`.
4. Optionally set the deal stages: `CRM_BITRIX24_STAGE_BOOKED` for new bookings (empty means the
   funnel's first stage) and `CRM_BITRIX24_STAGE_CANCELLED` (default `LOSE`). Stage ids are listed by
   `crm.status.list` with `ENTITY_ID=DEAL_STAGE`.

What the bot does in Bitrix24:

- finds the contact by phone with `crm.duplicate.findbycomm`, or creates it with `crm.contact.add`;
- creates a deal with `crm.deal.add` for every booking;
- moves the deal to the cancelled stage with `crm.deal.update`;
- adds client notes and handoff reasons as timeline comments with `crm.timeline.comment.add`.

An existing contact is looked up only by a confirmed phone: the WhatsApp number, or a contact
shared in Telegram. A phone typed by hand creates a new contact, so nobody can get linked to
someone else's card by typing their number.

### Assistant persona and greeting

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
  texts for the phone request.
- Every key is optional. Missing keys fall back to English defaults.

### Docker

```bash
docker build -t clinicbot .
docker run --env-file .env -p 8000:8000 -v clinicbot-data:/data clinicbot
```

### Tests

```bash
pytest
```

The tests make no network requests: the LLM, the channels and the CRM are replaced with fakes.

## Structure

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
- If a webhook secret is empty, that webhook is accepted without a check. Leave them empty only
  for local testing.
