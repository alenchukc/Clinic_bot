# CRM

[← Back to README](../README.md) · [Setup](SETUP.md) · [Channels](CHANNELS.md)

- [Providers](#providers)
- [Webhook](#webhook)
- [Bitrix24](#bitrix24)
- [How contacts are matched](#how-contacts-are-matched)

The bot creates a contact and a deal on every booking, moves the deal on cancellation and saves
client notes. The code itself, not the model, creates the CRM contact and deal after a booking and
moves the deal after a cancellation. If the CRM fails or times out, the error is logged and the
conversation goes on.

## Providers

Choose the provider with `CRM_PROVIDER`:

- `none` (default): no CRM.
- `webhook`: every event is sent as JSON to `CRM_WEBHOOK_URL`. Use it to connect any CRM through
  n8n, Make or Zapier.
- `bitrix24`: contacts, deals and comments in Bitrix24.

## Webhook

Webhook events: `booking_created`, `booking_cancelled`, `handoff`, `note_added`, `contact_updated`.
The body looks like `{"event": "...", "sent_at": "...", "data": {"client": {...}, ...}}`.
If `CRM_WEBHOOK_SECRET` is set, the `X-ClinicBot-Signature` header holds `sha256=<HMAC-SHA256 of the body>`.

## Bitrix24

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

## How contacts are matched

The tools never take a contact, deal or chat id from the model: the client is always the
one whose chat the message came from.

An existing contact is looked up only by a confirmed phone: the WhatsApp number, or a contact
shared in Telegram (see [Telegram for clients](CHANNELS.md#telegram-for-clients)). A phone typed by
hand creates a new contact, so nobody can get linked to someone else's card by typing their number.
