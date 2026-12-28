# Moderation Service

`moderation_svc` stores reports about messages and reviews, and the admin
tickets made from them. Other services file reports through a signed internal
API. Admins work on tickets from the **Tickets** page,
which calls this service through the gateway. The service also stores
[help tickets](#help-tickets), which people raise themselves.

From Docker containers use `http://moderation_svc:5000`. From the host machine
use `http://localhost:5057`. Through the gateway the API is at `/api/moderation/`.

## Report record

| Field | Notes |
|---|---|
| `id` | UUID, created by the service |
| `source` | `message` or `review` |
| `reporterId` | User who made the report |
| `reportedUserId` | User being reported. Must be different from `reporterId` |
| `reporterUsername`, `reportedUsername` | Optional names, shown to admins. Messaging fills them in |
| `collegeId` | College of the reported user. Empty sends the report to platform admins |
| `targetId` | ID of the reported message or review |
| `chatId` | Chat the message is in. Required for message reports, empty for reviews |
| `reason` | `harassment`, `spam`, `inappropriate` or `other`. [Automatic review tickets](#automatic-review-tickets) use `low_ratings` or `harsh_reviews`, which people can't choose |
| `details` | Optional text from the reporter, up to 1000 characters |
| `content` | Copy of the reported message: `text`, `fileName` and `sentAt`. Required for message reports. For a review, its stars and comment. Encrypted in the database |
| `status` | `open` when filed, `closed` when its ticket is resolved or dismissed |
| `createdAt` | UTC timestamp, set by the service |

## Reported message copy

Messaging stores messages encrypted with `MESSAGING_KEY`, and a message could
be deleted after it is reported. So each message report keeps its own copy of
the message, which messaging decrypts and sends with the report:

```json
{
  "text": "The reported message",
  "fileName": null,
  "sentAt": "2026-11-29T09:00:00+00:00"
}
```

`text` can be empty for a file message, but then `fileName` is required. The
text can be up to 5000 characters, the longest message messaging accepts. Only
the file name is copied, not the file.

Before saving, the moderation service encrypts the copy with AES-256-GCM using
`MODERATION_KEY`, the same method messaging uses. The moderation service never
needs `MESSAGING_KEY`, and only reported messages are copied. The copy is not
returned when a report is filed or listed; admins read it from `/reports/<id>`. If the
copy cannot be decrypted, for example because the key changed, the report
loads with `content` set to `null`.

## API

| Method | Path | Result |
|---|---|---|
| `POST` | `/internal/reports` | `201` with the new report, `400` if fields are missing or invalid, `401` if the signature is wrong, `409` if already reported, or `429` if over the report limit |
| `GET` | `/reports` | `200` with the reports the admin may see, newest first, without `content` |
| `GET` | `/reports/<id>` | `200` with the report and its decrypted `content`, or `404` |
| `GET` | `/tickets` | `200` with the admin's tickets, most recently updated first. Optional `status` filter |
| `GET` | `/tickets/summary` | `200` with active ticket counts per college. Platform admins only |
| `GET` | `/tickets/<id>` | `200` with the ticket, its reports and their decrypted copies, `history` and `canAct`, or `404` |
| `POST` | `/tickets/<id>/notes` | `201` with the ticket after adding an internal note |
| `POST` | `/tickets/<id>/status` | `200` after moving the ticket to `in_progress`, `resolved` or `dismissed` |
| `POST` | `/tickets/<id>/escalate` | `200` after a college admin passes the ticket to platform admins |
| `POST` | `/help-tickets` | `201` with the new help ticket, `400`, `403` if the account has nobody to ask, or `429` if over the limit |
| `GET` | `/help-tickets` | `200` with the help tickets the user raised, or with `view=queue` every one an admin can open. Optional `status` filter |
| `GET` | `/help-tickets/<id>` | `200` with the help ticket, its messages and `canAct`, or `404` |
| `POST` | `/help-tickets/<id>/replies` | `201` with the help ticket after adding a reply, or `409` if it is finished |
| `POST` | `/help-tickets/<id>/notes` | `201` with the help ticket after adding an internal note |
| `POST` | `/help-tickets/<id>/status` | `200` after moving the help ticket to `in_progress`, `resolved` or `dismissed` |
| `POST` | `/help-tickets/<id>/escalate` | `200` after a college admin passes the help ticket to platform admins |
| `GET` | `/health` | `200` with `{"status": "healthy"}` |

Every path under `/internal/` needs `X-Moderation-Signature`: the HMAC-SHA256
hex digest of the raw request body using `MODERATION_SHARED_SECRET`. This is
the same check the sessions service uses for the dashboard, with a separate
secret. If the secret is not set, every internal request is refused.

### Duplicates and the report limit

A person can have only one open report about the same message or review. Filing
it again returns `409` with "You have already reported this". Once the earlier
report is closed, it can be reported again. A unique partial index,
`one_open_report_per_target`, on `reporterId`, `source` and `targetId` for open
reports backs this up when two reports arrive at the same moment.

Each person can file up to `MODERATION_REPORT_LIMIT` reports (default 10) in
any rolling hour. More returns `429`. Reports older than an hour no longer
count. The duplicate check runs first, so reporting the same message again says
it is already reported even when the person is at the limit.

The calling service must check who the reporter is before filing. Messaging
files message reports from the **Report** link in chat, after checking that the
reporter is a member of the chat and that the message is from the other member.
See [reporting messages](messaging.md#reporting-messages).

### Reading reports

`/reports` and `/reports/<id>` are for admins signed in through the gateway.
The service checks the browser's `tutor_session` cookie with the users API at
`/users/me`, the same way the college service does, so no CSRF token is needed
for these `GET` requests.

| Account | Sees |
|---|---|
| `platform_admin` | Every report, including reports with no college |
| `college_admin` with a college | Only reports for their own college |
| Anyone else | `403` |

A college admin's `college_id` is only set after the college service confirms
they own that college, so the service uses it as the admin's college. See
[admin roles](users.md#admin-roles).

`/reports` takes optional filters:

- `status` - `open` or `closed`. Any other value returns `400`.
- `collegeId` - platform admins can list one college. A college admin asking for
  another college gets `403`.

A report outside a college admin's college returns `404` from `/reports/<id>`,
the same as a report that does not exist. Signed-out requests get `401`, and
`503` means the users API could not be reached.

## Tickets

A ticket collects every report about one message or review. The first report
opens a ticket, and later reports about the same thing join it while it is open
or in progress, so admins deal with it once and can see how many people
reported it and why. A unique partial index, `one_active_ticket_per_target`,
stops two reports that arrive together from opening two tickets. Filing a
report returns its `ticketId`.

| Field | Notes |
|---|---|
| `id` | UUID |
| `source`, `targetId`, `chatId` | The reported message or review |
| `reportedUserId`, `reportedUsername` | Who was reported. A name missing from the report is looked up from the users API when an admin views it, and saved |
| `collegeId` | College of the reports. Empty for reports with no college |
| `level` | `college` while it is with the college's admins, `platform` once escalated or if it has no college |
| `status` | `open`, `in_progress`, `resolved` or `dismissed` |
| `reportIds`, `reportCount`, `reasons` | The reports on the ticket and each reason given |
| `notes` | Internal notes: `text`, `authorId`, `authorUsername` and `createdAt`. Only admins see them |
| `escalatedAt` | When a college admin escalated it |
| `resolution` | Who resolved or dismissed it, when, and the [action](#acting-against-the-reported-user) taken |
| `createdAt`, `updatedAt` | UTC timestamps |

### Who handles a ticket

| Account | Sees | Can change |
|---|---|---|
| `college_admin` with a college | Every ticket for their college, including escalated ones | Their college's tickets that are not escalated |
| `platform_admin` | Every ticket from every college | Escalated tickets and tickets with no college |
| Anyone else | `403` | Nothing |

A ticket the admin cannot see returns `404`. Changing a ticket that is with the
other admins returns `403`, and changing a resolved or
dismissed ticket returns `409`. `GET /tickets/<id>` includes `canAct`, which the
dashboard uses to show or hide the actions.

It also includes `history`: other tickets about the same reported user, newest
first, with their status, reasons, report count and resolution. College admins
only get history from their own college; platform admins get all of it. Reports
filed before tickets existed are not included.

Ticket changes need the users-session CSRF token in `X-CSRFToken`. The service
checks it with the users API at `/auth/verify`, the same way the college
service does.

### Working on a ticket

- **Notes** - `POST /tickets/<id>/notes` with `{"note": "..."}`, up to 2000 characters.
- **Status** - `POST /tickets/<id>/status` with `{"status": "in_progress"}`,
  `"resolved"` or `"dismissed"`, and an optional `note`. Resolved and dismissed
  are final. They close the ticket's reports, so the same message can be
  reported again and starts a new ticket.
- **Act against the reported user** - add an `action` when resolving. See
  [below](#acting-against-the-reported-user).
- **Escalate** - a college admin sends `POST /tickets/<id>/escalate` with an
  optional `note`. The ticket moves to platform admins and becomes read-only for
  the college.

Reports filed before tickets existed have no ticket. They can still be read at
`/reports`.

### Acting against the reported user

Resolving a ticket can include one `action`:

| `action` | Also needs | Effect |
|---|---|---|
| `warn` | `userMessage` | The message is shown at the top of their pages until they select **I understand** |
| `mute` | `userMessage`, and `muteDays` of 1, 7 or 30 | They cannot send messages or files until it ends, but can still read. The message and end time are shown at the top of their pages |
| `suspend` | Nothing | They are signed out and cannot sign in. College or platform admins can lift it |
| `remove_tutor` | `userMessage` | They lose tutor status until a platform admin restores it, and see the message at the top of their pages. Their upcoming sessions as a tutor are cancelled. Platform admins only |
| `ban` | Nothing | Like a suspension, but only platform admins can ban someone or lift it. All their upcoming sessions are cancelled |

`userMessage` is up to 1000 characters and is seen by the reported user, unlike
notes. They are not told who reported them.

The users API decides whether the admin may act against that account, using the
admin's own session. See the
[rules](users.md#restricting-accounts). If it refuses or fails, the ticket is not changed.

For a ban or tutor removal, the service then asks the
[sessions service](sessions.md#suspended-banned-and-removed-people) to cancel
sessions that have not started. The other person in each one sees a notice with
the time and who it was with, but not why. The ticket's `resolution` has the number
of `cancelledSessions`. If cancelling fails, the account stays changed, the ticket
stays open and the admin is told to resolve it again, which is safe to repeat.
Undoing a ban or tutor removal does not book the sessions again.

Warnings and mutes are stored in the `sanctions` collection, with the ticket's
ID. If someone has several mutes, the one that ends last counts. A mute ends by
itself, or an admin can end it early. College admins see and unmute people muted
on their college's tickets, including ones platform admins resolved; platform
admins see and unmute everyone. Nobody can unmute themselves. The ticket's
`resolution` records who unmuted them and when.

- `GET /mutes` - everyone the admin can see who is muted now, listed once each.
- `POST /mutes/<user_id>/end` - unmutes someone by ending all their mutes the
  admin can see. Needs the CSRF token. Returns `404` if there are none.
- `GET /restrictions` - suspended and banned people and removed tutors the admin
  can see, with the ticket behind each and `canUndo`.
- `POST /restrictions/<user_id>/undo` - with `type` of `suspended`, `banned` or
  `tutor_removed`. Needs the CSRF token. The tickets behind it record who undid it
  and when. Lifting a suspension or ban covers all of the person's tickets.
- `GET /sanctions/me` - the signed-in user's unread warnings, tutor
  removals and cancelled sessions, and current mute.
- `POST /sanctions/me/<id>/acknowledge` - marks their own notice as read. Needs
  the CSRF token.
- `POST /internal/can-send` - messaging sends `{"userId": "..."}`, signed like a
  report, and gets `mutedUntil` and `suspendedAt`, the last time a ticket
  suspended or banned them. Each is `null` if it does not apply.

## Help tickets

Help tickets are raised by people themselves from the **Help** page. Admins work
on them in the same **Tickets** list as reports, with the same statuses, internal
notes and escalation. Admins can also reply to the person who raised the ticket.
Nobody is reported, so there is nobody to act against.

| Who raises it | Who handles it |
|---|---|
| Student, tutor or lecturer with a college | That college's admins (`level` is `college`) |
| `college_admin` with a college | Platform admins (`level` is `platform`) |
| `platform_admin`, or an account with no college | Cannot raise one; returns `403` |

The service sets the level and college from the signed-in account, so a request
cannot choose them. The person who raised a ticket can read it and reply, but
never sees its notes. Escalating moves it to platform admins; the college can
still read it but not change it. Platform admins can read every help ticket and
its notes, but only change ones raised or escalated to them. Anyone else gets
`404`.

| Field | Notes |
|---|---|
| `id` | UUID |
| `requesterId`, `requesterUsername` | Who raised it |
| `collegeId` | The requester's college |
| `level` | `college` or `platform` |
| `subject` | Up to 120 characters |
| `status` | `open`, `in_progress`, `resolved` or `dismissed` |
| `messages` | The request and its replies: `text` (up to 2000 characters), `authorId`, `authorUsername`, `fromAdmin` and `createdAt`. Left out of lists |
| `notes` | Internal notes, as on report tickets. Left out of lists and for the requester |
| `escalatedAt` | When a college admin escalated it |
| `resolution` | Who resolved or dismissed it, and when, with the `payment` decision for a dispute |
| `payment` | For a [session dispute](#session-disputes) only: the payment it holds |
| `createdAt`, `updatedAt` | UTC timestamps |

Resolved and dismissed are final, and end replies. Each person can raise 10 help
tickets in any rolling hour. Changes need the users-session CSRF token. If
another admin finishes or escalates a ticket first, the change returns `409`.
`/tickets/summary` counts help tickets as well as report tickets.

### Session disputes

`POST /help-tickets/session-disputes` with `sessionId` and `message` opens a help ticket that
holds the session's payment:

- A student complaining about a completed session during its dispute period.
- A tutor asking for part of the payment after a student cancelled less than 24 hours before,
  after the 14-day cooling-off period. The admin can give the tutor at most half the price, or
  refund the student less the usual cancellation fee (decision 036).

The service asks the [payments service](payments.md#disputes) to hold the payment first, and
only opens the ticket if it can. It returns `409` if the session cannot be disputed and `503`
if payments did not answer. Raising it again returns the same ticket with `200`. The ticket
belongs to the requester's college, and has a `payment` field: `sessionId`, `kind`
(`complaint` or `refund_dispute`), `tutorId`, `studentId`, `amount`, `stage` and `answerBy`.
Admins also get each person's username.

Both the student and the tutor can read the ticket and reply, and see each other's replies
and the admins'. They never see notes.

A complaint starts at the `tutor` stage, hidden from admins and from the ticket counts.
The tutor answers with `POST /help-tickets/session-disputes/answer`, sending `sessionId`,
`accept`, and a `message` when rejecting:

- **Accept:** the student is refunded in full and the ticket is resolved, with
  `resolution.byTutor`.
- **Reject:** the message is added to the ticket and the stage becomes `admins`.

If the tutor does not answer by `answerBy`, the payments worker calls
`/internal/session-disputes/unanswered`, which resolves the ticket with
`resolution.tutorDidNotAnswer`. A disputed refund starts at the `admins` stage.

A dispute cannot be dismissed. Resolving it needs `paymentOutcome`: `refund`, `partial_refund`
with `refundAmount` in cents, or `pay_tutor`. The payment is changed first. If payments refuses
or does not answer, the ticket stays open. The decision is saved in `resolution.payment`.

### Automatic refund tickets

The payments service calls `POST /internal/refund-alerts` when someone has too many refunds,
or for every chargeback. See [refund watch](payments.md#refund-watch). The body has `id`,
`kind` (`pair`, `person` or `chargeback`), `people`, `count`, `sessionIds`, `collegeId`, and
for a chargeback `chargeback` with its amount and reason. Sending the same `id` again opens
nothing new.

The ticket goes to the college's admins, or platform admins without a college. Its requester
is `automatic` and its details are in `automatic`. The people it is about cannot see it, so
admins cannot reply on it, but they can work on, escalate, resolve or dismiss it.

A chargeback also puts the student's account under review first, through the users service's
`/internal/users/<user_id>/review`. The account is suspended, so they cannot sign in or do
anything else, and `automatic.underReview` is the student's ID. Their upcoming sessions are then
[held](sessions.md#account-review-after-a-chargeback) through the sessions service. If either
service does not answer, the alert returns `503` and payments sends it again.

This ticket cannot be dismissed. Resolving it needs `accountOutcome`:

- **`reinstate`:** their held sessions are released first, then the student can use their
  account again and chooses whether to go ahead with each session, reschedule it or cancel it
  for a full refund. If the sessions service does not answer, the ticket stays open (`502`).
  Lifting a suspension from the restrictions list releases held sessions in the same way.
- **`close`:** the account is banned and the student's upcoming and held sessions are cancelled
  by an admin, so each is [refunded in full](payments.md#refunds). Their tutors are told. Only
  platform admins can ban, so a college escalates the ticket first.

The outcome is saved in `resolution.account`, with `resolution.cancelledSessions`.

On a session dispute or an automatic ticket, admins also get `history`: each person's refund
history from payments, with their username. It is `null` if payments did not answer.

### Review tickets

A reported review's ticket has `canHideReview`. Resolving it with `"hideReview": true` hides the
review through reviews_svc's `/internal/reviews/<id>/hide` first. If reviews_svc does not answer,
the ticket is not changed (`502`). `resolution.hiddenReview` records it. See
[reporting and hiding reviews](reviews.md#reporting-and-hiding-reviews).

### Automatic review tickets

reviews_svc calls `POST /internal/review-alerts` when someone gets, or gives, many low reviews.
The body has `id`, `kind` (`low_ratings` or `harsh_reviews`), `userId`, `collegeId`, `count`,
`days` and `reviews`, each with `text` and `createdAt`. It becomes a report from "Automatic
review check" about that person, with the reviews as its copy, and it skips the report limit.

The ticket's target is `<kind>:<userId>`, so there is one active ticket per person and kind.
An alert while that ticket's last report is still open returns `200` with `alreadyOpen` and
adds nothing. Admins act against the person as with any report. These tickets cannot hide a
review, because they are about many.

## Database

`moderation_db` runs on host port 27022 and stores its files in
`moderation_svc/moderation_db_data/`. On startup the service creates three
collections, each with a unique index on `id`:

| Collection | Holds |
|---|---|
| `reports` | Filed reports |
| `tickets` | Admin tickets made from reports |
| `help_tickets` | Help tickets, their replies and notes |

## Environment

MONGO_URI, MONGO_DB_NAME
Connection to `moderation_db`.

MODERATION_REPORT_LIMIT
Most reports one person can file in an hour. Optional; defaults to 10.

USERS_API_URL
Users API used to check admin sessions. Defaults to `http://gateway/api/users`;
going through the gateway keeps the users session binding the same as at login.

SESSIONS_API_URL
Sessions service used to cancel sessions. Without it, bans and tutor removals cannot be completed.

PAYMENTS_API_URL
Payments service used to hold and release payments for [session disputes](#session-disputes).

REVIEWS_API_URL
Reviews service used to [hide a reported review](#review-tickets).

USERS_INTERNAL_URL, COLLEGE_SYNC_TOKEN
The users service directly, and its service token, for putting an account under review after a
[chargeback](#automatic-refund-tickets).

MODERATION_SHARED_SECRET
Shared with the sessions, payments and reviews services and messaging. Generate it with:

```sh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

MODERATION_KEY
A base64-encoded 32-byte key for encrypting reported message copies. The
service does not start without a valid key. Generate it with:

```sh
python3 -c 'import base64,secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())'
```

Keep this key stable and back it up separately. Saved copies cannot be read
without the same key.

## Tests

```sh
.venv-auth/bin/python -m pytest tests/test_moderation_svc.py tests/test_moderation_tickets.py tests/test_help_tickets.py -q
```
