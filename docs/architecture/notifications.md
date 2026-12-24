# Notification Data Layer

This page describes the current notification models, notification service, and MongoDB data-access layer. The HTTP API is not implemented yet.

## Current flow

```text
Domain code
    | sends type, recipient, actor, and named event context
    v
NotificationService
    | builds and routes a NotificationEvent per recipient
    | checks NotificationPolicy.channels_for(...)
    v
NotificationStore interface
    |
    v
MongoNotificationDAO
    | persists and fetches notification documents
    v
Notification object
    | converts MongoDB documents to application dictionaries
    v
Caller / future dashboard API
```

`NotificationService` checks the role/type policy and sends center notifications to the store. `MongoNotificationDAO.save_event()` only persists events; it does not apply the policy itself.

## Data-layer files

- `Models/NotificationType.py` defines the supported notification type values.
- `Models/NotificationBody.py` maps each type to a display title and body. `build_notification_content(type, context)` formats available event context and supplies defaults for missing names or session details. The rendered body is separate from the stored context.
- `Models/NotificationEvent.py` describes one notification event for one recipient. It validates its identifiers, type, role, and data fields. `actor_id` identifies who triggered it; it may be null for system-generated notifications.
- `Models/NotificationPolicy.py` maps recipient roles and notification types to channels. `channels_for(role, type)` returns the enabled channels; currently the configured channel is `center`.
- `Models/NotificationStore.py` defines the storage contract independently of MongoDB.
- `notification_service.py` applies the role/type policy, creates events, and delegates saving and fetching to the store.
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
ticket.created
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

For the event-oriented flow, call `NotificationService.send_notification(...)` once per recipient. It checks the event's recipient role and type with `channels_for(...)`, creates a `NotificationEvent`, and calls `save_event(event)` when the `center` channel is enabled.

For example, the call supplies named context fields and the triggering actor; it does not need to construct or persist a repeated body string or an arbitrary payload:

```python
service.send_notification(
    user_id="student-42",
    message={
        "student_name": "Aisling",
        "tutor_name": "Rory",
        "session_date": "Friday",
        "session_time": "10:30",
        "link": "/sessions/session-123",
    },
    notification_type=NotificationType.SESSION_UPDATED,
    role="student",
    actor_id="tutor-7",
    group_key="session:session-123",
)
```

`save_event()` upserts an unread notification for the same recipient and resolved group key. Event-based documents store the type, actor, context derived from the event's named fields, link, and read/group metadata; they do not store the rendered title or body. The `Notification` object generates those display strings from the type and stored context when documents are fetched. On a matching unread notification, the DAO increments `count` and replaces the stored event details with the latest event. If the earlier notification has already been read, the next event creates a new unread notification. Each call increments the count; the DAO does not currently deduplicate repeated `event_id` values.

## Stored notification shape

MongoDB stores its generated identifier as `_id`; the `Notification` object exposes it as the string field `id`.

| Field | Meaning |
| --- | --- |
| `id` | String form of MongoDB's `_id` |
| `recipient_id` | User who receives this notification |
| `actor_id` | User who caused the event, or `null` for system events |
| `type` | A value from `NotificationType` |
| `title`, `body` | Display text generated from type and payload when an event-based notification is serialized. Direct `create_many()` records retain their supplied text. |
| `link` | Optional relative destination path |
| `payload` | Stored display context derived from the event's named fields |
| `read_at` | UTC timestamp when read; `null` means unread |
| `created_at` | UTC creation timestamp |
| `updated_at` | Latest event update timestamp, used by grouped notifications |
| `event_id` | Identifier for the latest event stored in this notification |
| `group_key` | Resolved grouping key |
| `count` | Number of events represented by this notification |

When serialized, timestamps are ISO-formatted strings. `Notification.is_read` is derived from whether `read_at` is non-null. The optional `actor_id` is notification context; audit history should remain in the platform's audit logs.

## Fetching and updating read state

`NotificationStore` and `MongoNotificationDAO` provide:

- `get(notification_id)` — fetch one notification by its MongoDB ObjectId.
- `list_for_user(user_id, unread_only=False, page=1, per_page=20)` — fetch that user's notifications newest first. The result includes `items`, `total`, `page`, `per_page`, and `has_next`.
- `unread_count(user_id)` — count notifications whose `read_at` is null.
- `mark_read(notification_id, user_id)` — set `read_at` only if the notification belongs to that user and is currently unread.
- `mark_all_read(user_id)` — mark all of that user's unread notifications and return the number changed.

The user ID is included in read updates so one recipient cannot mark another recipient's notification as read through the DAO.

## Group-key direction

The `group_key` is an optional string chosen by the caller; there is not yet a fixed group-key generator or final grouping policy. If omitted, the DAO uses `event_id` as the key, so separate event IDs do not group together by default.

Keys can be namespaced by the kind of thing being updated, for example:

```text
session:<session_id>
ticket:<ticket_id>
proposal:<proposal_id>:updates
```

These are examples, not finalized rules. The key should be the same for events intended to update one unread notification, and different for events that should remain separate. Because the DAO also matches on `recipient_id`, using the same key for multiple recipients keeps their notifications and read state independent.
