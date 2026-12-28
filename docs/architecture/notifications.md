# Notification Data Layer

This service provides a single source of truth for notification types, roles, delivery channels, and title/body templates. It persists in-app notifications and sends emails depending on the notification type (definition).

## Current flow

```text
Dashboard callback / other producer
    | sends type, recipient, actor, and named event context
    v
Notification HTTP endpoint
    | verifies signed dashboard requests
    v
NotificationService
    | builds and routes a NotificationEvent per recipient
    | checks the notification definition for role and delivery channels
    v
MongoNotificationDAO
    | persists and fetches notification documents
    v
Notification object
    | converts MongoDB documents to application dictionaries
    v
Caller / future dashboard API
```

`NotificationService` checks the notification definition, persists in-app events, and sends email when the definition enables it. `MongoNotificationDAO.save_event()` only persists events; it does not apply the policy itself. The send endpoint exempts its machine-to-machine POST from browser CSRF and authenticates it with `DASHBOARD_SHARED_SECRET` using `X-Dashboard-Signature`.

## Data-layer files

- `Models/NotificationType.py` defines the supported notification type values.
- `Models/NotificationDefinitions.py` is the single source for each type's roles, delivery channels, title/body templates, and optional fixed link. A fixed link takes precedence over a payload link. `build_notification_content(type, payload)` formats available context and supplies defaults.
- `Models/NotificationEvent.py` describes one notification event for one recipient. It validates its identifiers, type, role, and data fields. `actor_id` identifies who triggered it; it may be null for system-generated notifications.
- `notification_service.py` applies the role/type policy, creates events, and delegates saving and fetching to `MongoNotificationDAO`.
- `app.py` exposes the health check and `POST /send_notification/<notification_type>` endpoint.
- `Objects/Notification.py` represents a persisted notification. It converts MongoDB documents to dictionaries, formats timestamps, and exposes `is_read`.
- `notifications_dao/mongo_notification_dao.py` implements the storage contract using MongoDB.

The supported type values are:

```text
become_tutor_request.created
become_tutor_request.approved
session.created
session.updated
session.canceled
session.reminder
message.new
tutor_request.created
tutor_request.proposal
tutor_request.proposal.accepted
ticket_updated
college.created
```

## MongoDB setup

`MongoNotificationDAO` reads its connection settings from:

| Environment variable | Default |
| --- | --- |
| `MONGO_URI` | Required when no collection is passed to the constructor |
| `MONGO_DB_NAME` | `notification_db` |
| `MONGO_COLLECTION_NAME` | `notifications` |

The application that owns the DAO should call `connect_to_database()` to ping MongoDB and `ensure_indexes()` to create the recipient/date, recipient/read-state/date, and recipient/group/read-state indexes.

## Creating notifications

There are two storage operations:

### Direct creation

`create_many(recipient_ids, type, title, ...)` creates one notification document per recipient. It removes duplicate recipient IDs, validates the notification type and fields, and initializes each notification as unread (`read_at: None`). This operation does not group notifications.

### Event creation

For the event-oriented flow, call `NotificationService.send_notification(...)` once per recipient. It checks the recipient role and type against the notification definition, saves an in-app event when enabled, and sends email when enabled.

For example, the call supplies named context fields and the triggering actor; it does not need to construct or persist a repeated body string or an arbitrary payload:

```python
service.send_notification(
    recipient_id="student-42",
    recipient_role="student",
    notification_type=NotificationType.SESSION_UPDATED,
    payload={
        "student_name": "Aisling",
        "tutor_name": "Rory",
        "session_date": "Friday",
        "session_time": "10:30",
        "link": "/sessions/session-123",
    },
    actor_id="tutor-7",
)
```

`recipient_email` is separate from the template payload. When email is enabled and no address is supplied, the notification service looks it up by recipient ID using a private users-service endpoint. Configure the same non-empty `NOTIFICATION_USER_LOOKUP_TOKEN` on both services; the public profile does not expose email. Online-presence-based email suppression is not implemented yet; enabled email is sent regardless of whether the recipient is online.

New-message notifications are sent both in-app and by email. They always link to `/messages` on `PUBLIC_BASE_URL`, regardless of a supplied payload link. After the messaging socket acknowledges that a text message was persisted, the browser calls the authenticated dashboard callback. The dashboard verifies the chat against the messaging service, looks up the other participant's role, and signs the request to the notification service. It does not send the message text or require the participant's email. The callback is best-effort; delivery is not retried if the browser closes or a service is unavailable.

`save_event()` inserts a separate unread notification for each event. Event-based documents store the type, actor, template payload, link, and read metadata; they do not store the rendered title or body. The payload includes the recipient role only when the notification definition has role-specific text. The `Notification` object generates display strings from the type and payload when documents are fetched.

## Stored notification shape

MongoDB stores its generated identifier as `_id`; the `Notification` object exposes it as the string field `id`.

| Field | Meaning |
| --- | --- |
| `id` | String form of MongoDB's `_id` |
| `recipient_id` | User who receives this notification |
| `actor_id` | User who caused the event, or `null` for system events |
| `type` | A value from `NotificationType` |
| `title`, `body` | Display text generated from type and payload when an event-based notification is serialized. Direct `create_many()` records retain their supplied text. |
| `link` | Optional destination URL, prefixed with `PUBLIC_BASE_URL` for event-based notifications |
| `payload` | Stored display context derived from the event's named fields |
| `read_at` | UTC timestamp when read; `null` means unread |
| `created_at` | UTC creation timestamp |
| `updated_at` | Timestamp of the notification event |
| `event_id` | Unique identifier for the event |
| `count` | Number of events represented by this notification; currently `1` |

When serialized, timestamps are ISO-formatted strings. `Notification.is_read` is derived from whether `read_at` is non-null. The optional `actor_id` is notification context; audit history should remain in the platform's audit logs.

## Fetching and updating read state

`MongoNotificationDAO` provides:

- `get(notification_id)` — fetch one notification by its MongoDB ObjectId.
- `list_for_user(user_id, unread_only=False, page=1, per_page=20)` — fetch that user's notifications newest first. The result includes `items`, `total`, `page`, `per_page`, and `has_next`.
- `unread_count(user_id)` — count notifications whose `read_at` is null.
- `mark_read(notification_id, user_id)` — set `read_at` only if the notification belongs to that user and is currently unread.
- `mark_all_read(user_id)` — mark all of that user's unread notifications and return the number changed.

The user ID is included in read updates so one recipient cannot mark another recipient's notification as read through the DAO.

The dashboard displays an unread-count badge and marks all notifications read
when the notification center opens. Its read-state endpoints use the
authenticated dashboard user and require CSRF protection for the update.
Dashboard-to-notification-service list, count, and mark-read requests are signed
with `DASHBOARD_SHARED_SECRET`, binding each request to its method and path.

Guide for notification post payload structure is located in `/notification_svc/guide.md` within the repository, providing details on required fields, optional fields, and example payloads for creating notifications.
