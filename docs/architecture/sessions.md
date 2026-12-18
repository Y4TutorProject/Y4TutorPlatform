# Sessions Service

`sessions_svc` stores the sessions students request and the ones that are booked, and
tells the reviews and payments services when a session is booked, completed or
cancelled. Scheduling and calendar features build on it under YGPT-34 and YGPT-33.
People use it from the [dashboards and Messages](dashboard.md#sessions).

From Docker containers use `http://sessions_svc:5000`. From the host machine use
`http://localhost:5056`. Through the gateway the API is at `/api/sessions/`.

## Requests

A request becomes a session only when the student pays:

1. The student asks a tutor for a time, with `POST /proposals`.
2. The tutor accepts and sets the price. It cannot change after that.
3. The student pays through the [payments service](payments.md).
4. Payments calls `/internal/payments/confirm`, which creates the session with the
   same ID as the request.

Confirming checks both accounts again and that the session has not started. If it
can no longer be booked the answer is `409`, and payments refunds the student.

| Status | Meaning |
|---|---|
| `requested` | Waiting for the tutor. It has no price yet |
| `open` | Accepted, and waiting for the student to pay |
| `confirmed` | Paid for and booked |
| `closed` | Turned down or cancelled before payment. `closedBy` is `tutor` or `student` |
| `failed` | Paid for, but it could no longer be booked |

A request must start in the future and last at most 8 hours. The price must be from €0.50
to €1,000.

## Session record

| Field | Notes |
|---|---|
| `id` | UUID, the same as the request |
| `tutorId`, `studentId` | Must be different users |
| `moduleId` | Module the session is for |
| `startTime`, `endTime` | UTC timestamps as strings |
| `status` | `booked`, `completed` or `cancelled` |
| `price` | Whole cents, for example `2500` is €25.00 |
| `cancelledBy`, `cancelledAt` | `student`, `tutor` or `admin`, and when |

A session starts as `booked` and can change once, to `completed` or
`cancelled`. Trying to change it again returns `409 Conflict`. The worker completes
a session once its end time passes. A session that has started cannot be cancelled.

## API

Every endpoint except `/health` and the `/internal/` ones needs the dashboard signature, the same as the
messaging service: send `X-Dashboard-Signature`, the HMAC-SHA256 hex digest of
the raw request body using `DASHBOARD_SHARED_SECRET`. For `GET` requests the
body is empty.

| Method | Path | Result |
|---|---|---|
| `POST` | `/proposals` | `201` with the new request, `400` if a field is invalid, or `403`, `409` or `503` from the [account check](#suspended-banned-and-removed-people) |
| `GET` | `/proposals/<id>` | `200`, or `404` |
| `POST` | `/proposals/<id>/accept` | `200` with the price set, `400`, `403`, `404`, `409` or `503` |
| `POST` | `/proposals/<id>/close` | `200`, `403`, `404`, or `409` if it is booked or closed |
| `GET` | `/users/<id>/sessions` | `200` with their requests, each with its session if it was booked |
| `GET` | `/sessions/<id>` | `200`, or `404` |
| `POST` | `/sessions/<id>/cancel` | `200`, `403`, `404`, or `409` if it started or is not booked |
| `POST` | `/test/sessions/<id>/complete` | `200`, `403`, `404`, or `409` if not booked. Only when `DEV_MODE` is on |
| `POST` | `/internal/payments/confirm` | `201` with the session, `200` if it already exists, `404`, `409` or `503` |
| `POST` | `/internal/cancel-upcoming` | `200` with the sessions cancelled for a moderation ticket |
| `GET` | `/health` | `200` |

The body of an accept, close or cancel request has the `userId` of the person asking. Payments
signs `/internal/payments/confirm` with `EVENTS_SHARED_SECRET` in
`X-Payments-Signature`.

## Suspended, banned and removed people

When a student sends a request, when the tutor accepts it and before it is booked, the service asks the users API about both people at
`/internal/users/<user_id>/restrictions`, with `X-College-Sync-Token`.

| Response | When |
|---|---|
| `403` | The person asking is suspended, banned, unknown, or a tutor whose status was removed |
| `409` | The other person is. The message does not say which |
| `503` | The users API cannot answer, so nothing is saved |

Booking a paid request returns `409` for either person.

Someone whose tutor status was removed can still book as a student.

A suspension keeps sessions that are already booked. After a ban or tutor removal,
moderation calls `/internal/cancel-upcoming` with `userId`, `ticketId` and
`tutorOnly`. The body is signed with `MODERATION_SHARED_SECRET` in
`X-Moderation-Signature`. It cancels booked sessions that have not started, or only
the ones the person teaches if `tutorOnly` is true, and sends `session.cancelled`
for each. The ticket ID is saved on each session, so calling it again returns the
same sessions without sending the events twice.

## Events

After each change the service sends an event to the services that need it:

| Event | Sent to |
|---|---|
| `session.booked` | payments |
| `session.completed` | reviews and payments |
| `session.cancelled` | payments |

Each event is a `POST` to `<service URL>/events/sessions` with the body
`{"event": "...", "session": {...}}`. The `X-Sessions-Signature` header is the
HMAC-SHA256 hex digest of the body using `EVENTS_SHARED_SECRET`. Receiving
services must check this signature.

Events are saved on the session in the same write as the change, so one cannot be
lost. `sessions_worker` (`python -m sessions_svc.worker`) sends them, and tries again
every 15 seconds if a service does not accept one. Services may therefore get the same
event twice. Events for a service with no URL are not saved.

## Environment

MONGO_URI, MONGO_DB_NAME, MONGO_COLLECTION_NAME
Connection to `sessions_db`.

DASHBOARD_SHARED_SECRET
Shared with the dashboard to sign requests to this service.

MODERATION_SHARED_SECRET
Shared with the moderation service to sign requests to cancel sessions.

USERS_API_URL, COLLEGE_SYNC_TOKEN
Users API and service token for checking accounts. Booking returns `503` without them.

DEV_MODE
Turns on the [test buttons](dashboard.md#session-test-buttons). Keep it off in deployment.

EVENTS_SHARED_SECRET
Shared with the reviews and payments services to sign events. Generate it with:

```sh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

REVIEWS_API_URL, PAYMENTS_API_URL
Base URLs of the reviews and payments services. Events for a service with no URL are not saved.
