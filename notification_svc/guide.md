# Notification messages and payload fields

Payload fields below are the values used to personalize each message. They are
not strictly required: missing values use the defaults listed at the end of this
guide. `module` has an empty default, so provide it for tutor approval messages.

## Student

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| Session created | `{actor_name} has created a new session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session updated | `{actor_name} has updated the session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session canceled | `{actor_name} has canceled the session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session reminder | `Reminder: the session for {student_name} with {tutor_name} is on {session_date} at {session_time}.` | `student_name`, `tutor_name`, `session_date`, `session_time` |
| New message | `{actor_name} sent you a message: {link}` | `actor_name` |
| Tutoring request | `{student_name} requested tutoring in {subject}.` | `student_name`, `subject` |
| Tutoring proposal | `{tutor_name} proposed a tutoring session for {subject} on {session_date} at {session_time}.` | `tutor_name`, `subject`, `session_date`, `session_time` |
| Tutoring proposal accepted | `{student_name} accepted your tutoring proposal for {subject}.` | `student_name`, `subject` |
| Ticket created | `Your ticket has been successfully created and will be acted on soon.` | None |

## Tutor

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| Tutor application approved | `Your request to tutor {module} has been approved!` | `module` |
| Session created | `{actor_name} has created a new session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session updated | `{actor_name} has updated the session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session canceled | `{actor_name} has canceled the session for {student_name} with {tutor_name} on {session_date} at {session_time}.` | `actor_name`, `student_name`, `tutor_name`, `session_date`, `session_time` |
| Session reminder | `Reminder: the session for {student_name} with {tutor_name} is on {session_date} at {session_time}.` | `student_name`, `tutor_name`, `session_date`, `session_time` |
| New message | `{actor_name} sent you a message: {link}` | `actor_name` |
| Tutoring request | `{student_name} requested tutoring in {subject}.` | `student_name`, `subject` |
| Tutoring proposal | `{tutor_name} proposed a tutoring session for {subject} on {session_date} at {session_time}.` | `tutor_name`, `subject`, `session_date`, `session_time` |
| Tutoring proposal accepted | `{student_name} accepted your tutoring proposal for {subject}.` | `student_name`, `subject` |

## Lecturer

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| New tutor application | `{actor_name} has requested to become a tutor.` | `actor_name` |
| Tutoring request | `{student_name} requested tutoring in {subject}.` | `student_name`, `subject` |

## College admin

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| New tutor application | `{actor_name} has requested to become a tutor.` | `actor_name` |
| Tutoring request | `{student_name} requested tutoring in {subject}.` | `student_name`, `subject` |
| Ticket created | `A new ticket has been created by {actor_name}. Please review and respond.` | `actor_name` |

## Platform admin

| Notification | Message | Payload fields to provide |
| --- | --- | --- |
| Ticket created | `A new ticket has been created by {actor_name}. Please review and respond.` | `actor_name` |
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
| `subject` | `the selected subject` |
| `module` | Empty string |

For notification types without a fixed destination, `link` may be supplied as
an optional relative path. Do not include `link` in a new-message payload: the
service builds its `/messages` destination from `PUBLIC_BASE_URL` and removes
any payload `link` before saving it. For ticket notifications, the service adds
`recipient_role` to the stored payload internally to select the student-specific
message; callers pass the role as `recipient_role` to the notification service
and do not need to add it to `payload`.
