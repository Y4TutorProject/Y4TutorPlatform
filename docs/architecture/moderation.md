# Moderation Service

`moderation_svc` stores reports about messages and reviews, and will store the
admin tickets made from them. Other services file reports through a signed
internal API. Later tickets add the rest:

- YGPT-102 - endpoints for admins to fetch reports
- YGPT-103 - duplicate and rate-limit checks
- YGPT-78 - the admin ticket system, including routing tickets to college or platform admins

From Docker containers use `http://moderation_svc:5000`. From the host machine
use `http://localhost:5057`. Through the gateway the API is at `/api/moderation/`.

## Report record

| Field | Notes |
|---|---|
| `id` | UUID, created by the service |
| `source` | `message` or `review` |
| `reporterId` | User who made the report |
| `reportedUserId` | User being reported. Must be different from `reporterId` |
| `collegeId` | College of the reported user. Empty sends the report to platform admins |
| `targetId` | ID of the reported message or review |
| `chatId` | Chat the message is in. Required for message reports, empty for reviews |
| `reason` | `harassment`, `spam`, `inappropriate` or `other` |
| `details` | Optional text from the reporter, up to 1000 characters |
| `content` | Copy of the reported message: `text`, `fileName` and `sentAt`. Required for message reports. Encrypted in the database |
| `status` | `open` when filed, `closed` when dealt with |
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
returned when a report is filed; admins will read it through YGPT-102. If the
copy cannot be decrypted, for example because the key changed, the report
loads with `content` set to `null`.

## API

| Method | Path | Result |
|---|---|---|
| `POST` | `/internal/reports` | `201` with the new report, `400` if fields are missing or invalid, or `401` if the signature is wrong |
| `GET` | `/health` | `200` with `{"status": "healthy"}` |

Every path under `/internal/` needs `X-Moderation-Signature`: the HMAC-SHA256
hex digest of the raw request body using `MODERATION_SHARED_SECRET`. This is
the same check the sessions service uses for the dashboard, with a separate
secret. If the secret is not set, every internal request is refused.

The calling service must check who the reporter is before filing. Messaging
files message reports from the **Report** link in chat, after checking that the
reporter is a member of the chat and that the message is from the other member.
See [reporting messages](messaging.md#reporting-messages).

When admin endpoints are added, fetching reports must be scoped by role:
college admins see their own college's reports and platform admins see every
college's (YGPT-102). See [admin roles](users.md#admin-roles).

## Database

`moderation_db` runs on host port 27022 and stores its files in
`moderation_svc/moderation_db_data/`. On startup the service creates two
collections, each with a unique index on `id`:

| Collection | Holds |
|---|---|
| `reports` | Filed reports |
| `tickets` | Admin tickets made from reports (YGPT-104) |

## Environment

MONGO_URI, MONGO_DB_NAME
Connection to `moderation_db`.

MODERATION_SHARED_SECRET
Shared with the services that file reports (messaging, and later reviews). Generate it with:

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
.venv-auth/bin/python -m pytest tests/test_moderation_svc.py -q
```
