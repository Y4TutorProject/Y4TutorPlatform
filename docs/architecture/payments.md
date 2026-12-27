# Payments Service

`payments_svc` takes payment for sessions and tips, holds the money on the platform, makes
refunds and pays tutors. Disputed payments are held until an admin decides them.

From Docker containers use `http://payments_svc:5000`. From the host machine use
`http://localhost:5058`. The gateway only exposes the webhook.

## How a payment works

1. A student [requests a session](sessions.md#requests) and the tutor accepts at a price.
   When the student pays, the dashboard calls `/checkouts` for the address of Stripe's page.
2. Stripe's webhook marks the payment as paid. The page the student returns to is not
   proof of payment.
3. `payments_worker` asks the sessions service to book the session, then holds the money.

```mermaid
stateDiagram-v2
    [*] --> awaiting_payment
    awaiting_payment --> confirming: Paid
    confirming --> held: Session booked
    confirming --> refund_pending: Could not be booked
    held --> payout_due: Dispute period over
    payout_due --> paid_out: Payout sent
    held --> refund_pending: Cancelled
    held --> refund_review: Student cancelled late
    refund_review --> refund_pending: Tutor accepts or does not answer
    refund_review --> disputed: Tutor disputes
    held --> complaint_review: Student reports a problem
    complaint_review --> refund_pending: Tutor accepts or does not answer
    complaint_review --> disputed: Tutor rejects
    disputed --> refund_pending: Admin refunds in full
    disputed --> partial_refund_pending: Admin refunds part
    partial_refund_pending --> payout_due: Part refunded
    disputed --> payout_due: Admin pays the tutor
    refund_pending --> refunded
```

`payments_worker` (`python -m payments_svc.worker`) does the work that needs another
service, and tries again every 15 seconds if one is down. Each status change checks the
old status in the same write, so a repeated request cannot refund twice.

## Refunds

| Cancelled by | Refund |
|---|---|
| Tutor, or an admin's ban or tutor removal | In full |
| Student, 24 hours or more before the start | In full |
| Student, less than 24 hours before | The tutor has 24 hours to dispute it. Otherwise it is made in full |

A disputed refund is held for an admin, as [below](#disputes). The rule is in `refund_policy.py`.

A checkout stays open for 60 minutes and only one is open at a time. If a student still
manages to pay twice, the second payment is refunded.

## Dispute period

When a session is completed, the payment stays held until 24 hours after the scheduled end
time, saved as `disputeEndsAt`. The worker then marks it `payout_due`.

## Disputes

Both kinds of dispute hold the payment, and the
[moderation service](moderation.md#session-disputes) opens a help ticket for each. It calls
`/internal/disputes`, which saves the ticket's ID as `disputeTicketId`.

- **Complaint:** a student selects **Report a problem** on a completed session during its
  dispute period. The payment becomes `complaint_review`, and the tutor has 24 hours
  (`complaintReviewEndsAt`) to answer through `/internal/complaints/answer`. Accepting refunds
  the student in full. Rejecting makes it `disputed`, for an admin. If the tutor does not
  answer, the worker asks moderation to close the ticket, then refunds the student.
- **Disputed refund:** a tutor disputes the refund after a student cancels late. It goes
  straight to `disputed`.

Nothing moves a `disputed` payment on until an admin resolves the ticket, choosing one of:

| Outcome | What happens |
|---|---|
| `refund` | The student is refunded in full |
| `partial_refund` | The worker refunds `refundAmount`, saved as `refundedAmount`, then the rest is owed to the tutor straight away |
| `pay_tutor` | The tutor is owed the payment straight away, without the rest of the dispute period |

The decision is saved as `disputeDecision`. Asking again with the same decision is safe, but
it cannot be changed. After a partial refund, the payout is worked out on what is left, and
Stripe keeps the whole card fee. Stripe chargebacks (YGPT-147) are not handled yet.

## Tips

After a completed session, a student can tip the tutor from €1 to €100. The dashboard calls
`/tips`, which is refused with `409` unless payments has heard the session was completed and
its payment is `held`, `payout_due` or `paid_out`.

A tip is a payment of its own, saved in `payments` with the ID `tip-<session ID>`, `kind:
"tip"` and `tipFor` set to the session. It goes through Stripe's checkout like a session, so
a second payment for the same tip is refunded. Each session can have one tip, and a student
who changes the amount before paying gets a new checkout. Once paid it goes straight to
`payout_due`, with no dispute period, and is not refunded if the session is.

The platform takes no share of a tip. The tutor gets the tip less its own card fee, in their
next payout. `/payments/lookup` returns each session's tip, with its amount and status.

## Payouts

Money can be paid out once its dispute period is over and Stripe has released it, which
can take a few days after the student pays.

- **Monthly:** on the 15th (UTC), everything that is ready is paid out.
- **Early:** a tutor can take out everything that is ready at any time.

Stripe's charges come off first. The platform keeps 15% of what is left from sessions and the
tutor gets the rest, along with their [tips](#tips):

| Charge | Amount, with VAT | Taken |
|---|---|---|
| Card fee | What Stripe charged for that payment | Before the split |
| Account fee | €2.46 | Before the split, from the tutor's first payout each month only |
| Payout fee | 0.25% + €0.10, plus VAT | Once per payout. Before the split for a monthly payout, and from the tutor's share for an early one |

For two €25 sessions paid for with EU cards and taken out early:

| | |
|---|---|
| Paid by students | €50.00 |
| Card fees | −€1.54 |
| Account fee | −€2.46 |
| Platform's 15% of €46.00 | −€6.90 |
| Payout fee | −€0.25 |
| **Tutor gets** | **€38.85** |

The account and payout fees are in `payout_policy.py`. Update them if Stripe's prices change.
`PLATFORM_FEE_PERCENT` is saved on each payment, so changing it does not affect sessions
already agreed. Payouts under €1 wait until the tutor has earned more. Stripe keeps its card
fee when a payment is refunded, so each refund costs the platform that fee.

### Sending the money

A tutor first gives Stripe their details on a page opened from their dashboard. Until then
their money waits. Anything that was due by the last 15th is sent within an hour or so of
their account being approved.

Starting a payout saves it in `payouts` and locks the tutor's account with `openPayoutId`, so
two payouts cannot include the same session or both take the account fee. The worker then
transfers the money, and Stripe pays it into the tutor's bank on its daily schedule. If the
transfer fails, the worker tries again. It first looks for a transfer already made for that
payout, so the tutor is not paid twice.

## API

| Method | Path | Called by | Result |
|---|---|---|---|
| `POST` | `/checkouts` | Dashboard | `200` with the payment page address, `409` if already paid, or `502` if Stripe is unavailable |
| `POST` | `/payments/lookup` | Dashboard | `200` with the payments for `sessionIds`, each with its tip |
| `POST` | `/tips` | Dashboard | `200` with the payment page address, `400` if `amount` is not €1 to €100, `409` if the session cannot be tipped or was already tipped, or `502` |
| `POST` | `/refund-reviews` | Dashboard | `200` when the tutor accepts, or `409` if this tutor has no refund to answer |
| `POST` | `/internal/disputes` | Moderation | `200` with the payment held, or `409` if this person cannot dispute it now |
| `POST` | `/internal/complaints/answer` | Moderation | `200` with the tutor's answer, or `409` if the complaint is not waiting for them |
| `POST` | `/internal/disputes/resolve` | Moderation | `200`, `400` if the outcome or refund is invalid, or `409` if it was not disputed or was decided differently |
| `POST` | `/payouts/summary` | Dashboard | `200` with what the tutor is owed and their past payouts |
| `POST` | `/payouts/account-link` | Dashboard | `200` with Stripe's page for the tutor's details, or `502` |
| `POST` | `/payouts` | Dashboard | `201`, or `409` if `amount` is no longer right or nothing can be paid |
| `POST` | `/test/automatic-payout` | Dashboard, when `DEV_MODE` is on | `201`, or `409` if there is nothing to pay |
| `POST` | `/test/skip-dispute-period` | Dashboard, when `DEV_MODE` is on | `200`, or `409` if there is nothing to skip |
| `POST` | `/events/sessions` | `sessions_worker` | `200`, or `400` if the event is invalid |
| `POST` | `/webhooks/stripe` | Stripe, through `/api/payments/webhooks/stripe` | `200`, or `400` if the webhook is invalid |
| `GET` | `/health` | Anyone | `200` |

Dashboard requests are signed with `DASHBOARD_SHARED_SECRET` and session events with
`EVENTS_SHARED_SECRET`. A wrong signature returns `401`. The dashboard checks that the
signed-in user is the right student or tutor.

## Payment providers

The rest of the service uses the `PaymentProvider` interface in
`providers/PaymentProvider.py`. `StripeProvider` is the only provider so far.
It creates checkouts, makes refunds, pays tutors and turns webhooks into a `PaymentEvent`. Stripe's
`checkout.session.completed` becomes `payment.succeeded`. Other events are ignored.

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
docker compose up -d --build payments_svc payments_worker gateway
stripe trigger payment_intent.succeeded
```

Each event should return `200`. To test a whole payment, request a
session from the student dashboard, accept it as the tutor, then pay with card `4242 4242 4242 4242`, any
future expiry date and any CVC. Keep `stripe listen` running, or the payment is not seen.

To test a payout, pay with `4000 0000 0000 0077` instead. Its money can be paid out straight
away, while other test cards take days to clear. Then use the
[test buttons](dashboard.md#session-test-buttons).

## Environment

Neither `payments_svc` nor `payments_worker` starts if a Stripe value is blank or the key is a live one.

MONGO_URI, MONGO_DB_NAME
Connection to `payments_db`.

DASHBOARD_SHARED_SECRET
Checks requests from the dashboard.

MODERATION_SHARED_SECRET, MODERATION_API_URL
For requests to and from the moderation service about disputes.

EVENTS_SHARED_SECRET, SESSIONS_API_URL
For checking session events and booking paid sessions.

DEV_MODE
Turns on the [test buttons](dashboard.md#session-test-buttons). Keep it off in deployment.

PUBLIC_BASE_URL
Where Stripe sends the student back to.

PLATFORM_FEE_PERCENT
The platform's share after Stripe's charges, as a whole percentage. Defaults to 15.

PAYMENT_PROVIDER
The provider to use. Defaults to `stripe`.

STRIPE_SECRET_KEY
Stripe test key, starting with `sk_test_`.

STRIPE_WEBHOOK_SECRET
Checks that webhooks came from Stripe.
