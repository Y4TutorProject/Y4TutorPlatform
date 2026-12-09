# Sessions Service

`sessions_svc` stores tutoring sessions and tells the reviews and payments
services when a session is booked, completed or cancelled. It is deliberately
minimal. Booking, scheduling and calendar features build on it under YGPT-34
and YGPT-33.

Until then, sessions can be created from the student dashboard with the
[session test controls](dashboard.md#session-test-controls).

From Docker containers use `http://sessions_svc:5000`. From the host machine use
`http://localhost:5056`. Through the gateway the API is at `/api/sessions/`.

## Session record

| Field | Notes |
|---|---|
| `id` | UUID, created by the service |
| `tutorId`, `studentId` | Must be different users |
| `moduleId` | Module the session is for |
| `startTime`, `endTime` | Timestamps as strings |
| `status` | `booked`, `completed` or `cancelled` |
| `price` | Whole cents, for example `2500` is €25.00 |

A session starts as `booked` and can change once, to `completed` or
`cancelled`. Trying to change it again returns `409 Conflict`.

## API

Every endpoint except `/health` and `/internal/cancel-upcoming` needs the dashboard signature, the same as the
messaging service: send `X-Dashboard-Signature`, the HMAC-SHA256 hex digest of
the raw request body using `DASHBOARD_SHARED_SECRET`. For `GET` requests the
body is empty.

| Method | Path | Result |
|---|---|---|
| `POST` | `/sessions` | `201` with the new session, `400` if fields are missing or invalid, or `403`, `409` or `503` from the [account check](#suspended-banned-and-removed-people) |
| `GET` | `/sessions/<id>` | `200`, or `404` |
| `POST` | `/sessions/<id>/complete` | `200`, `404`, or `409` if not booked |
| `POST` | `/sessions/<id>/cancel` | `200`, `404`, or `409` if not booked |
| `POST` | `/internal/cancel-upcoming` | `200` with the sessions cancelled for a moderation ticket |
| `GET` | `/health` | `200` |

## Suspended, banned and removed people

Before saving a booking, the service asks the users API about both people at
`/internal/users/<user_id>/restrictions`, with `X-College-Sync-Token`.

| Response | When |
|---|---|
| `403` | The student is suspended, banned or unknown |
| `409` | The tutor is suspended, banned, unknown or had their tutor status removed. The message does not say which |
| `503` | The users API cannot answer, so nothing is booked |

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

If a service URL is not set, the event is logged and skipped. If sending fails,
the error is logged and the session change still succeeds. Events are not
retried.

## Environment

MONGO_URI, MONGO_DB_NAME, MONGO_COLLECTION_NAME
Connection to `sessions_db`.

DASHBOARD_SHARED_SECRET
Shared with the dashboard to sign requests to this service.

MODERATION_SHARED_SECRET
Shared with the moderation service to sign requests to cancel sessions.

USERS_API_URL, COLLEGE_SYNC_TOKEN
Users API and service token for checking accounts. Booking returns `503` without them.

EVENTS_SHARED_SECRET
Shared with the reviews and payments services to sign events. Generate it with:

```sh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

REVIEWS_API_URL, PAYMENTS_API_URL
Base URLs of the reviews and payments services. Events for a service with no URL are skipped.
