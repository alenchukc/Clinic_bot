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
The `Contact` line is a link that opens the client: `wa.me/<number>` for WhatsApp, `t.me/<username>`
(or the profile by id) for Telegram, and `instagram.com/<username>` for Instagram. The client's phone
and name follow it.

1. Create a bot with @BotFather and put its token into `TELEGRAM_BOT_TOKEN`.
2. Add the bot to the managers' group and put the group id into `TELEGRAM_CHAT_ID`.

## Assistant persona and greeting

The assistant has no made-up name: it introduces itself as the clinic's online (AI) assistant and
never pretends to be a person. Its greeting and other texts are set in the `assistant` section of
the clinic file, no code changes needed:

```json
"assistant": {
  "default_language": "ru",
  "greeting": {
    "ru": "Здравствуйте! Это онлайн-ассистент стоматологии «{clinic_name}» 🦷\nПодскажу цены, свободное время и запишу на приём — например, «сколько стоит чистка?» или «запишите на завтра». Чем помочь?",
    "en": "Hi! This is the virtual assistant of {clinic_name} 🦷\nI can share prices, check free times and book your visit — e.g. \"How much is a cleaning?\" or \"Book me for tomorrow\". How can I help?",
    "kk": "Сәлеметсіз бе! Бұл «{clinic_name}» стоматологиясының онлайн-көмекшісі 🦷\nБағаларды айтып, бос уақытты тауып, қабылдауға жазып беремін. Немен көмектесейін?"
  },
  "welcome_back": {"ru": "С возвращением! Чем помочь?", "en": "Welcome back! How can I help?", "kk": "..."},
  "tone": "Warm, calm and to the point, like a caring clinic receptionist.",
  "emoji": true,
  "ask_help": {"ru": "Чем могу помочь?", "en": "How can I help?", "kk": "Немен көмектесейін?"},
  "foreign_contact": {"ru": "Пожалуйста, отправьте свой контакт кнопкой ниже ...", "en": "..."},
  "share_phone_button": {"ru": "Отправить номер телефона", "en": "Share phone number"}
}
```

- Texts are given per language: `{"ru": ..., "en": ..., "kk": ...}`. A plain string also works and
  counts as the `default_language` text. `{clinic_name}` is filled in by the code.
- A good greeting is 2-3 lines: who we are, what the assistant can do, a question and one or two
  example requests.
- The greeting is sent by the code, not the model:
  - First message from a new client: if it is only "привет", "здравствуйте", "салем", "hi" and so on,
    the client gets just the greeting and the LLM is not called. If it contains a question, the
    greeting and the model's answer come in one message.
  - A client who comes back after more than 12 hours gets the short `welcome_back` text instead.
  - The greeting is saved to the chat history, so the model does not greet again.
- The language of the greeting, `welcome_back` and the templates follows the client's
  message: Kazakh letters (ә, ғ, қ, ң, ө, ұ, ү, һ, і) or words such as "салем" mean `kk`, other
  Cyrillic means `ru`, Latin letters mean `en`. A message without letters (a time, an emoji) or a bare
  "yes"/"да"/"ok" keeps the language of the client's earlier messages; the first such message and
  Telegram `/start` get the `default_language` text. If a language is missing, the
  `default_language` text is used, then the English one.
- The system prompt is in English and pins the reply language to the client's latest message;
  it switches only when the client does. Service names from the clinic data are translated.
- The prompt has RESPONSE PATTERNS (a structure per situation: price questions, booking, "too
  expensive", fear of treatment, rescheduling or cancelling, urgent pain, complaints and discounts,
  off-topic questions, requests for a person) and FORMAT RULES, with short examples in Russian,
  English and Kazakh. Prices in the examples come from the clinic file.
- `emoji: false` forbids emoji in the model's replies; the emoji in the templates are edited in the
  `templates` section itself.
- `ask_help` answers an empty message. `foreign_contact` and `share_phone_button` are the Telegram
  texts for the phone request (see [Telegram for clients](CHANNELS.md#telegram-for-clients)).

### Templates

Booking confirmation, cancellation, handoff, urgent cases, "I'll check with the administrator" and
the error message are written by the code from the `templates` section of the clinic file, in
`ru`, `en` and `kk`. Placeholders: `{clinic_name}`, `{address}` and `{phone}` come from the clinic
data, `{service}`, `{date}` and `{time}` from the booking. A placeholder the code does not know is
left as it is and logged as a warning. Services can have `names` in other languages, used in the
templates: `"names": {"en": "Dental X-ray", "kk": "Тіс рентгені"}`. See also
[Response consistency](../README.md#response-consistency).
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
