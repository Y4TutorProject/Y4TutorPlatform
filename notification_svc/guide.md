# Notification messages and payload fields

## Batch notifications

`POST /send_notification_batch/<notification_type>` is a server-to-server
endpoint. Sign the exact JSON request body with the
same `X-Dashboard-Signature` used by `POST /send_notification/<type>`.
For example, use `/send_notification_batch/tutor_request_created`:

```json
{
  "batch_id": "notification-batch-123",
  "recipient_ids": ["tutor-1", "tutor-2"],
  "recipient_role": "tutor",
  "actor_id": "student-1",
  "payload": {
    "request_id": "request-123",
    "student_name": "Aisling",
    "module_name": "Maths"
  }
}
```

`batch_id` is a caller-generated, globally unique ID for this notification
operation. Reuse it with the same type, role, actor and payload when retrying;
use a new ID for a different operation. `recipient_ids` contains user IDs and
may be empty. Every recipient in a batch shares `recipient_role`. `actor_id`
and `payload` are optional. Email addresses are resolved by user ID when the
notification policy requires email. For tutoring-request notifications,
`payload.request_id` is required and must contain only letters, digits,
hyphens or underscores. The service uses it to build
`/requests/<request_id>` and stores it in each recipient's payload.

The response contains `succeeded`, `failed`, and `conflicted` lists of user
IDs. A 202 means all notifications were saved and any emails were queued, not
that emails have been delivered. A 503 means at least one notification could
not be saved; retry with the same batch ID. A 409 means the batch ID
was reused with different notification details for at least one recipient;
other recipients may already have been processed. A 400 indicates invalid
input, with no writes.

A unique index prevents duplicate in-app notifications for the same batch and
recipient. For email-enabled types, the email job is stored atomically with
the notification. The `notification_email_worker` Compose service resolves
addresses and sends queued email in the background. Failed deliveries retry
automatically with backoff; logs report failures. A five-minute lease allows
another worker to recover an interrupted job.

SMTP cannot guarantee exactly-once delivery: an email may be sent twice if its
outcome or the subsequent database update is uncertain, or if an attempt
exceeds the lease. The existing single-recipient endpoint continues to send
email synchronously. Previously stored tutoring-request batch notifications
are not deduplicated against this new generic batch API.

Payload fields below are the values used to personalize each message. Missing
message values use the defaults listed at the end of this guide. Fields used
in a link template are required. `module` has an empty default, so provide it
for tutor approval messages.

## Student

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| Session created | `{actor_name} has created a new session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session updated | `{actor_name} has updated the session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session canceled | `{actor_name} has canceled the session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session reminder | `Reminder: the session for {student_name} with {tutor_name} is on {session_date} at {session_time}.` | `student_name`, `tutor_name`, `session_date`, `session_time` |
| New message | `{actor_name} sent you a message: {link}` | `actor_name` |
| Tutoring request | `{student_name} requested tutoring in {module_name}. View request here: {link}` | `request_id`, `student_name`, `module_name` |
| Tutoring proposal | `{tutor_name} proposed a tutoring session for your request {request_id}. View proposal here: {link}` | `tutor_name`, `module_name`, `session_date`, `session_time`, `request_id`, `link` |
| Tutoring proposal accepted | `{student_name} accepted your tutoring proposal for {module_name}.` | `student_name`, `module_name` |
| Ticket updated | `An update has been made to your ticket. View more information here: {link}` | `link` |

## Tutor

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| Tutor application approved | `Your request to tutor {module} has been approved!` | `module` |
| Session created | `{actor_name} has created a new session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session updated | `{actor_name} has updated the session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session canceled | `{actor_name} has canceled the session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session reminder | `Reminder: the session for {student_name} with {tutor_name} is on {session_date} at {session_time}.` | `student_name`, `tutor_name`, `session_date`, `session_time` |
| New message | `{actor_name} sent you a message: {link}` | `actor_name` |
| Tutoring request | `{student_name} requested tutoring in {module_name}. View request here: {link}` | `request_id`, `student_name`, `module_name` |
| Tutoring proposal | `{tutor_name} proposed a tutoring session for {module_name} on {session_date} at {session_time}.` | `tutor_name`, `module_name`, `session_date`, `session_time` |
| Tutoring proposal accepted | `{student_name} accepted your tutoring proposal for {module_name}.` | `student_name`, `module_name` |

## Lecturer

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| New tutor application | `{actor_name} has requested to become a tutor.` | `actor_name` |
| Tutoring request | `{student_name} requested tutoring in {module_name}. View request here: {link}` | `request_id`, `student_name`, `module_name` |

## College admin

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| New tutor application | `{actor_name} has requested to become a tutor.` | `actor_name` |
| Tutoring request | `{student_name} requested tutoring in {module_name}. View request here: {link}` | `request_id`, `student_name`, `module_name` |

## Platform admin

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| College created | `College: {actor_name} has been added to the platform.` | `actor_name` |

## Defaults and special fields

Missing payload values use these defaults:

| Field | Default |
| --- | --- |
| `actor_name` | `Someone` |
| `student_name` | `A student` |
| `tutor_name` | `a tutor` |
| `session_date` | `a date to be confirmed` |
| `session_time` | `a time to be confirmed` |
| `module_name` | `the selected module` |
| `module` | Empty string |

For notification types without a fixed destination, `link` may be supplied as
an optional relative path. Do not include `link` in a new-message payload: the
service builds its `/messages` destination from `PUBLIC_BASE_URL` and removes
any payload `link` before saving it.
