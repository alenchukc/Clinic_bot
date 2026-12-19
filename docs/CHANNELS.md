# Channels

[← Back to README](../README.md) · [Setup](SETUP.md) · [CRM](CRM.md)

- [Overview](#overview)
- [WhatsApp: GREEN-API](#whatsapp-green-api)
- [WhatsApp: Meta Cloud API](#whatsapp-meta-cloud-api)
- [Telegram for clients](#telegram-for-clients)
- [Instagram Direct](#instagram-direct)
- [Webhook checks](#webhook-checks)
- [Channel limitations](#channel-limitations)

## Overview

| Channel | API | Webhook |
|---|---|---|
| WhatsApp | GREEN-API, a regular WhatsApp account connected by QR code | `POST /webhook/greenapi` |
| WhatsApp | WhatsApp Business Cloud API from Meta | `GET/POST /webhook/meta` |
| Telegram | Telegram Bot API | `POST /webhook/telegram` |
| Instagram Direct | Instagram API with Unified Login (Instagram Login also supported) | `GET/POST /webhook/instagram` |

All channels can work at the same time. The reply goes back through the channel the message came from.
Chat ids keep the channel: WhatsApp ids stay as they are, Telegram ones start with `tg:`,
Instagram ones with `ig:`.

Webhooks need a public HTTPS address. For local testing use a tunnel such as ngrok.
Set up only the channels you need. How to start the server: [Setup](SETUP.md#running-the-server).

## WhatsApp: GREEN-API

1. Create an instance at console.green-api.com and scan the QR code with WhatsApp.
2. Put `GREENAPI_INSTANCE_ID` and `GREENAPI_TOKEN` into `.env`.
3. In the instance settings set the webhook URL to `https://<your-domain>/webhook/greenapi`,
   enable incoming messages, and set `webhookUrlToken` to the same value as `GREENAPI_WEBHOOK_TOKEN`.

## WhatsApp: Meta Cloud API

1. Create an app of type Business at developers.facebook.com and add the WhatsApp product.
2. From WhatsApp > API Setup copy the phone number id into `META_PHONE_NUMBER_ID`.
3. Create a permanent token for a system user in Business Settings with the
   `whatsapp_business_messaging` permission and put it into `META_ACCESS_TOKEN`.
   The temporary token from API Setup expires in 24 hours.
4. From App Settings > Basic copy the app secret into `META_APP_SECRET`.
5. Choose any string for `META_VERIFY_TOKEN`.
6. In WhatsApp > Configuration set the callback URL to `https://<your-domain>/webhook/meta`,
   the verify token to `META_VERIFY_TOKEN`, and subscribe to the `messages` field.

## Telegram for clients

1. Use the manager bot or create a separate one for clients and put its token into
   `TELEGRAM_CLIENT_BOT_TOKEN`. If it is empty, `TELEGRAM_BOT_TOKEN` is used for both
   (see [Manager chat](SETUP.md#manager-chat)).
2. Put a random string into `TELEGRAM_WEBHOOK_SECRET` (only `A-Z a-z 0-9 _ -`).
3. Register the webhook:

   ```bash
   python -m scripts.set_telegram_webhook https://<your-domain>/webhook/telegram
   ```

`/start` gets the same greeting as the first message in any channel, without calling the LLM
(see [Assistant persona and greeting](SETUP.md#assistant-persona-and-greeting)).
Telegram does not give the client's phone, so the bot asks for it before
booking and shows a "Share phone number" button. A shared contact is accepted only if it is the
sender's own.

## Instagram Direct

The bot uses Instagram API with Unified Login (Facebook Login for Business):
a system user token and the `graph.facebook.com` host.

1. Switch the Instagram account to a professional one (Business or Creator) and link it to a
   Facebook Page in a Meta business portfolio.
2. Create an app of type Business at developers.facebook.com and add the Instagram product
   (API setup with Facebook login) and Webhooks.
3. In Business Settings create a system user, give it the app, the Page and the Instagram
   account, and generate a permanent token with `instagram_basic`,
   `instagram_manage_messages`, `pages_manage_metadata` and `pages_show_list`.
   Put it into `INSTAGRAM_ACCESS_TOKEN`.
4. Put the Instagram professional account id into `INSTAGRAM_ACCOUNT_ID`.
   Replies are sent to `POST https://<INSTAGRAM_GRAPH_HOST>/<INSTAGRAM_GRAPH_VERSION>/<INSTAGRAM_ACCOUNT_ID>/messages`
   with the token in the `Authorization: Bearer` header.
5. From App Settings > Basic copy the Meta app secret into `INSTAGRAM_APP_SECRET`
   (webhook signatures are checked with it) and choose any `INSTAGRAM_VERIFY_TOKEN`.
6. In Webhooks > Instagram set the callback URL to `https://<your-domain>/webhook/instagram`,
   the verify token to `INSTAGRAM_VERIFY_TOKEN`, and subscribe to `messages`.

`INSTAGRAM_GRAPH_HOST` defaults to `graph.facebook.com`. An app that already has
Instagram API with Instagram Login can keep using it: set `INSTAGRAM_GRAPH_HOST=graph.instagram.com`,
put the Instagram user token into `INSTAGRAM_ACCESS_TOKEN` and the Instagram app secret
into `INSTAGRAM_APP_SECRET`.

The bot asks Instagram clients for their phone before booking.

On a client's first message the bot asks the Graph API for their username and name
(`GET /<user id>?fields=username,name` with the same token) and keeps them, so manager alerts
link to the client's profile. If Instagram does not return them, the alert shows the user id.

## Webhook checks

Every webhook is checked: GREEN-API by `GREENAPI_WEBHOOK_TOKEN`, Meta and Instagram by the
`X-Hub-Signature-256` signature, Telegram by the `X-Telegram-Bot-Api-Secret-Token` header.
Repeated message ids are ignored, and replies are generated in a background task.

If a webhook secret is empty, that webhook rejects every request with 503, so a forgotten
setting never opens it to anyone. For local testing without secrets set
`ALLOW_INSECURE_WEBHOOKS=true`; the server then logs a warning on start. Never use it in production.

Each chat may send at most `RATE_LIMIT_MESSAGES` messages (10 by default) in
`RATE_LIMIT_WINDOW_SECONDS` (60); extra messages are dropped without a reply, so one client
cannot run up LLM costs. A client may hold at most `max_upcoming_bookings` future appointments
(3 by default, set in the clinic file); to book more they reschedule or cancel one.

Errors from Telegram, GREEN-API, Meta, Bitrix24 and the CRM webhook are logged with the service
name and status code only, never with the URL, because some of these URLs contain tokens.

## Channel limitations

- With the Meta WhatsApp API and Instagram the bot can reply only within 24 hours after the client's
  last message. It always answers incoming messages, so this matters only for messages sent later,
  such as reminders.
- Instagram messages are limited to 1000 bytes in UTF-8, so longer replies are sent as several messages.
- Text messages only.
