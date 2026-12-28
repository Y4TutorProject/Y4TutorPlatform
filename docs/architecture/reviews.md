# Reviews

`reviews_svc` lets students and tutors review each other after a completed session
(YGPT-74). Each completed session opens a **review window**. While it is open, the student
and the tutor can each leave one review of the other: 1 to 5 stars and an optional comment.
Both people are asked for their review on their [sessions list](dashboard.md#sessions).
Tutors' ratings show on the [Find page](dashboard.md#tutor-matching) and move them a
little in the list, and tutors see a student's rating on their requests.

From Docker containers use `http://reviews_svc:5000`. From the host machine use
`http://localhost:5060`. The gateway does not expose it: browsers use the
[dashboard routes](#dashboard-routes), which sign each request with
`DASHBOARD_SHARED_SECRET` and fill in the signed-in person. Its data is in `reviews_db`,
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

## Who can review

Each review is one document in `reviews`:

| Field | Meaning |
| --- | --- |
| `sessionId`, `moduleId` | The completed session and its module |
| `reviewerId`, `revieweeId` | Who wrote it and who it is about |
| `direction` | `student_to_tutor` or `tutor_to_student` |
| `rating` | A whole number of stars from 1 to 5 |
| `comment` | Up to 1000 characters, or `null`. Spaces at either end are removed |
| `createdAt`, `updatedAt` | UTC times. Reviews can't be changed yet, so they are the same |

A review is saved only if:

- the session has a review window, so it was completed (otherwise `404`)
- the reviewer is its student or tutor (otherwise `403`)
- the window has not closed (otherwise `409`, with the date it closed)
- the reviewer has not already reviewed it (otherwise `409`). A unique index on
  `sessionId` and `reviewerId` keeps this true when two requests arrive at once.

The reviewee and direction come from the window, so the person reviewed is always the other
person in the session.

## API

The dashboard signs these requests in the `X-Dashboard-Signature` header.

| Method and path | Does |
| --- | --- |
| `POST /reviews` | Saves a review from `sessionId`, `reviewerId`, `rating` and `comment`. Returns `201` with the review |
| `GET /users/<id>/reviews?as=tutor` | Reviews about someone as a tutor, newest first, at most 100, and `summary` with `count` and `average` to one decimal place. `as=student` gives the reviews tutors left about them |
| `POST /ratings` | Average ratings for up to 200 people in one role, from `userIds` and `as` (`tutor` or `student`): `{"ratings": {id: {"count", "average"}}}`. Someone with no reviews has `count` 0 and `average` `null` |
| `GET /users/<id>/review-windows` | The completed sessions they can still review, the soonest to close first: `sessionId`, `moduleId`, `role`, `otherUserId`, `sessionEndedAt` and `closesAt` |

Errors return `{"error": "..."}` with a message that can be shown as it is.

## Dashboard routes

`dashboard_svc/routes/reviews.py` passes these on to reviews_svc for signed-in people.
Through the gateway they are under `/api/dashboard/`.

| Method and path | Does |
| --- | --- |
| `POST /reviews` | Leaves a review as the signed-in person, from `sessionId`, `rating` and `comment` |
| `GET /reviews/pending` | Their sessions still to review, each with the other person's `displayName` |
| `GET /users/<id>/reviews?as=tutor` | Reviews about someone as a tutor or student, each with `reviewerName` |

If reviews_svc can't be reached, they return `502` with "This is unavailable right now. Try
again soon."

## Settings

EVENTS_SHARED_SECRET
The same value as in sessions_svc. Without it every event is refused.

DASHBOARD_SHARED_SECRET
The same value as in the dashboard. Without it every review request is refused.

REVIEW_WINDOW_DAYS
How many days after a session ends its review window stays open. Defaults to 14. The
service does not start with a value below 1.

`REVIEWS_API_URL` in sessions_svc and the dashboard is `http://reviews_svc:5000` in Docker Compose.
