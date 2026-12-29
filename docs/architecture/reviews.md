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
| `id` | UUID, used to report or hide the review. Reviews saved before YGPT-89 have none |
| `sessionId`, `moduleId` | The completed session and its module |
| `reviewerId`, `revieweeId` | Who wrote it and who it is about |
| `direction` | `student_to_tutor` or `tutor_to_student` |
| `rating` | A whole number of stars from 1 to 5 |
| `comment` | Up to 1000 characters, or `null`. Spaces at either end are removed |
| `collegeId` | The reviewer's college, so reports and automatic tickets go to its admins. `null` without one |
| `hidden` | `null`, or `at` and `ticketId` once an admin hides it. Hidden reviews are kept but are left out of every list, average and automatic check |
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
| `POST /reviews/<id>/report` | Reports a review to admins, from `reporterId`, `reporterUsername`, `reason` (`harassment`, `spam`, `inappropriate` or `other`), optional `details` up to 1000 characters and `collegeId`. Returns `201`. Writers can't report their own review, and hidden reviews give `404`. moderation_svc's `409` (already reported) and `429` (too many reports) are passed on |

moderation_svc signs `POST /internal/reviews/<id>/hide` in the `X-Moderation-Signature` header,
with the `ticketId` of the ticket that hid it. Hiding a review twice keeps the first.

Errors return `{"error": "..."}` with a message that can be shown as it is.

## Dashboard routes

`dashboard_svc/routes/reviews.py` passes these on to reviews_svc for signed-in people.
Through the gateway they are under `/api/dashboard/`.

| Method and path | Does |
| --- | --- |
| `POST /reviews` | Leaves a review as the signed-in person, from `sessionId`, `rating` and `comment` |
| `GET /reviews/pending` | Their sessions still to review, each with the other person's `displayName` |
| `GET /users/<id>/reviews?as=tutor` | Reviews about someone as a tutor or student, each with `reviewerName` and `canReport`: true for anyone but the writer, when the review has an `id` |
| `POST /reviews/<id>/report` | Reports a review as the signed-in person, from `reason` and `details` |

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

MODERATION_API_URL, MODERATION_SHARED_SECRET
moderation_svc, for review reports and automatic tickets, and the secret it signs hide
requests with. The same secret as in moderation_svc.

REVIEW_ALERT_COUNT, REVIEW_ALERT_DAYS
How many low reviews in how many days raise an automatic ticket. Default 3 and 30. The
service does not start with either below 1.

DASHBOARD_API_URL, NOTIFICATIONS_SHARED_SECRET
The dashboard, which passes [notifications](#notifications) on, and the secret they are signed
with. The same secret as in the dashboard and payments_svc. Without both, none are sent.

`REVIEWS_API_URL` in sessions_svc and the dashboard is `http://reviews_svc:5000` in Docker Compose.

## Reviews on the profile

The profile page has a **Reviews** section with the reviews about the signed-in person in the
role they are using: from students when they are using the platform as a tutor, from tutors
when they are a student. It shows their average and each review, newest first, each with
**Report**. With no reviews it says who can review them and for how long.

## Reporting and hiding reviews

On a tutor's card under **Read reviews**, and in **Reviews** on the profile, each review the
signed-in person didn't write has a **Report** button. It opens a form under the review with the reason and optional details for
admins. The report joins the review's [moderation ticket](moderation.md#tickets), and the copy
admins see is the stars and comment.

An admin resolving that ticket can tick **hide this review**. moderation_svc hides it before the
ticket is resolved, so if reviews_svc doesn't answer the ticket stays open. Admins can also
warn, mute or take other action against the writer, as for any report.

## Automatic tickets for low reviews

After a review of 1 or 2 stars, reviews_svc counts the shown low reviews in the last
`REVIEW_ALERT_DAYS` days:

- about the reviewee: a `low_ratings` alert, "gets many low ratings"
- written by the reviewer: a `harsh_reviews` alert, "gives many low ratings"

At `REVIEW_ALERT_COUNT` or more it saves an alert in `review_alerts`, at most one of each kind
per person in that time, and sends it to moderation_svc's `/internal/review-alerts` with the
reviews it counted. An alert moderation doesn't accept stays unsent and is tried again after
the next review. See decision log entry 040.

## Notifications

reviews_svc tells people through the dashboard, which passes each notification on to
notification_svc. See [notifications from other services](dashboard.md#notifications-from-other-services).

- When a review window opens, the student and tutor each get `review_requested`, with the
  session date and the last day to review. It links to the sessions list.
- When a review is saved, the person reviewed gets `review_received` with its stars, linking to
  the reviews on their profile.

Each is saved in `notifications` with a key, such as `review_requested:<session ID>:student`, and
sent straight after. A repeated session event opens no new window, so nobody is asked twice.
If the dashboard or notification_svc is down, the review or event is still saved, and the
notification is sent after the next event or review, marked as a retry. Refused, `not_sent`,
`expired` after 24 hours and deleted after 30 days work as in
[payments](payments.md#notifications).
