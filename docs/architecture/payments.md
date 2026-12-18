# Payments Service

`payments_svc` keeps a payment record for each tutoring session and receives
webhooks from the payment provider. It does not take payments yet. Charging
students and paying tutors are added under YGPT-92.

From Docker containers use `http://payments_svc:5000`. From the host machine use
`http://localhost:5058`. The gateway only exposes the webhook.

## API

| Method | Path | Called by | Result |
|---|---|---|---|
| `POST` | `/events/sessions` | `sessions_svc` | `200`, `400` if the event or session is invalid, or `401` if the signature is wrong |
| `POST` | `/webhooks/stripe` | Stripe, through `/api/payments/webhooks/stripe` | `200`, or `400` if the webhook is invalid |
| `GET` | `/health` | Anyone | `200` |

## Session events

The [sessions service](sessions.md#events) sends an event when a session is booked,
completed or cancelled. The `X-Sessions-Signature` header is checked with
`EVENTS_SHARED_SECRET` before the body is read.

There is one record per session in the `payments` collection:

| Field | Notes |
|---|---|
| `sessionId` | Unique |
| `tutorId`, `studentId` | From the session |
| `amount` | Whole cents, from the session price |
| `sessionStatus` | `booked`, `completed` or `cancelled` |

Events are not retried, so a completed or cancelled event creates the record if the
booked event was missed. A repeated booked event does not change an existing record.

## Payment providers

The rest of the service uses the `PaymentProvider` interface in
`providers/PaymentProvider.py`. `StripeProvider` is the only provider so far.
`read_webhook` checks a webhook is genuine and returns it as a `PaymentEvent`, with
the provider's event name changed to ours:

| Stripe | Payments service |
|---|---|
| `payment_intent.succeeded` | `payment.succeeded` |
| `payment_intent.payment_failed` | `payment.failed` |
| Anything else | `ignored` |

To add a provider, write a class with the same methods, add it to `make_provider` in
`app.py`, and add its webhook path to the gateway.

## Webhooks

A provider can send the same event more than once. Handled event IDs are saved in
`provider_events`, and an event that has been handled is not handled again. It is
saved after handling, so an event that fails is handled when it is next sent. Two
copies arriving together could both be handled, so handling must be safe to repeat.

## Test webhooks locally

Install the [Stripe CLI](https://docs.stripe.com/stripe-cli), then run:

```sh
stripe login
stripe listen --all-snapshot --forward-to localhost:8080/api/payments/webhooks/stripe
```

Set the `whsec_` value it prints as `STRIPE_WEBHOOK_SECRET` in `.env`, then run these in
another terminal:

```sh
docker compose up -d --build payments_svc gateway
stripe trigger payment_intent.succeeded
```

## Environment

The service does not start if a Stripe value is blank or the key is a live one.

MONGO_URI, MONGO_DB_NAME
Connection to `payments_db`.

EVENTS_SHARED_SECRET
Shared with the sessions service to check session events.

PAYMENT_PROVIDER
The provider to use. Defaults to `stripe`.

STRIPE_SECRET_KEY
Stripe test key, starting with `sk_test_`.

STRIPE_WEBHOOK_SECRET
Checks that webhooks came from Stripe.
