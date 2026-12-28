# Reviews

`reviews_svc` will let students and tutors review each other after a completed session
(YGPT-74). So far it opens a **review window** for each completed session. The review
form, the rules for who can review and the review API build on these windows in later cards.

From Docker containers use `http://reviews_svc:5000`. From the host machine use
`http://localhost:5060`. The gateway does not expose it yet. Its data is in `reviews_db`,
on `localhost:27025` from the host.

## Review windows

When a session is completed, [sessions_svc](sessions.md) sends a signed
`session.completed` event to `POST /events/sessions`. The body is signed with
`EVENTS_SHARED_SECRET` in the `X-Sessions-Signature` header, as it is for payments.
reviews_svc refuses an unsigned or wrongly signed event with `401`, and anything other
than a completed session with its `id`, `studentId` and `tutorId` with `400`.

Each event saves one document in `review_windows`:

| Field | Meaning |
| --- | --- |
| `sessionId` | The completed session. There is one window per session |
| `studentId`, `tutorId` | The two people who can review each other |
| `moduleId` | The module the session was for |
| `sessionEndedAt` | The session's end time in UTC. If it can't be read, when the event arrived |
| `openedAt` | When the event arrived |
| `closesAt` | `sessionEndedAt` plus `REVIEW_WINDOW_DAYS` |

The sessions worker sends an event again if it was not accepted, so the same event can
arrive twice. The second one returns `200` with `"opened": false` and leaves the first
window unchanged.

## Settings

EVENTS_SHARED_SECRET
The same value as in sessions_svc. Without it every event is refused.

REVIEW_WINDOW_DAYS
How many days after a session ends its review window stays open. Defaults to 14. The
service does not start with a value below 1.

`REVIEWS_API_URL` in sessions_svc defaults to `http://reviews_svc:5000` in Docker Compose.
