# Student tutoring requests

`student_request_svc` stores students' requests for tutoring by module. These
are separate from direct tutor proposals and paid sessions in the
[sessions service](sessions.md). Creating, listing and updating requests are
implemented

The dashboard calls `http://student_request_svc:5000` in Docker Compose. The
service is also published at `http://localhost:5061`. Nginx does not expose
its API directly as it is intended to be accessed internallythrough the dashboard.

## Dashboard flow

The signed-in student opens **My requests** at `/requests/myrequests` to see their
requests, status and proposal counts. The page looks up module names through
the LMS service and displays a warning if the lookup fails.

The create and edit forms submit a module, description, preferred time and
location, plus an optional budget. The dashboard takes the student and college
IDs from the signed-in user for creation. For edits it first checks the
submitted ID against the user's requests; the service enforces ownership again.
Successful creates and updates redirect to **My requests** with a flash message.
The dashboard protects its forms with a session and CSRF token.

After creation, the dashboard attempts to look up module tutors and send a
batch notification. The request has already been saved; Failed notifications do not affect the saved request.
The notification link uses `/requests/<request_id>` (to be implemented)

Tutors can call `GET /requests/student-requests/<student_id>?module_id=<id>`.
The dashboard checks the tutor's module membership with the LMS, then signs the
verified module ID into the service request. A failed membership check denies
access; an unavailable LMS or request service returns `503`.

## Service API and authorization

| Method | Path | Current behavior |
| --- | --- | --- |
| `POST` | `/requests` | Creates a student's own request and returns it with `201` |
| `GET` | `/requests/<student_id>` | Lists the student's own requests, or the requests for the tutor's signed module scope |
| `PUT` | `/requests/<request_id>` | Updates an owned, editable request and returns it with `200` |
| `POST` | `/proposals/<proposal_id>/select` | Selects a pending proposal for an owned request; rejects other pending proposals |
| `POST` | `/proposals/<proposal_id>/decline` | Lets the selected tutor decline, reopening the request and restoring proposals rejected by that selection |

Every call requires `X-Request-Context` and `X-Dashboard-Signature`. The
dashboard sets the context from the verified user: `user_id`, `college_id`,
`roles`, `tutor_modules`, `issued_at` and a unique `nonce`. It signs the UTF-8
bytes of `METHOD`, decoded request path, exact context header and raw body,
joined with newline characters, using HMAC-SHA256 and
`DASHBOARD_SHARED_SECRET`. The service rejects missing, tampered, expired
(more than five minutes old), future-dated beyond five minutes, and reused
contexts. It stores nonces in MongoDB with a TTL; if that store is unavailable,
authentication fails closed.

The service trusts the dashboard to obtain identity and roles from the users
service and to check tutor modules with the LMS before signing them. Anyone
with the shared secret can impersonate users, so keep it private and restrict
access to trusted services. The service filters all reads by college; a tutor
sees only the student's requests in the signed module scope. Only the owning
student may update a request, and the ownership and status checks are atomic
with the update. A missing, non-owned, accepted or cancelled request returns
`404`. Updates accept only `moduleId`, `description`, `preferredTime`,
`location` and `budget`.

For example, the service accepts this creation body:

```json
{
  "studentId": "student-1",
  "moduleId": "module-1",
  "collegeId": "college-1",
  "description": "Help with algebra",
  "preferredTime": "2027-01-15T14:00",
  "location": "Library",
  "budget": 20
}
```

`studentId` and `collegeId` are optional in the body; if present they must
match the signed identity. The other fields except `budget` are required.
The service does not yet validate their types or contents. The returned `id`
is a generated UUID in hexadecimal form. `status` defaults to `Open`, and
`acceptedProposalId`, `sessionId`, `createdAt` and `updatedAt` default to
null. Timestamps are not automatically populated by the current constructor.

## Storage and limitations

The service reads `MONGO_URI` and `MONGO_DB_NAME` (default
`student_request_db`). It connects and creates indexes on startup. The
`requests` collection has a unique index on `id`; the `proposals` collection
has unique indexes on `id` and on `(requestId, tutorId)`. Each list result
includes a count of the proposals stored for that request.

Proposal creation, selection and decline require MongoDB transactions. The
Compose configuration runs `student_request_db` as a single-node replica set.
Selection and decline currently update proposal state only; they are not yet
connected to session requests, payments or notifications.
Back up existing request data before deploying the replica-set change.

Possible future work:

- having a publish/subscribe mechanism for request-created events to notify interested services.
