# Moderation Service

`moderation_svc` will store message reports and the admin tickets made from
them. It is a scaffold for now: it connects to its database and answers
`/health`. Reports and tickets are added by later tickets:

- YGPT-98 - internal API for messaging and reviews to file reports
- YGPT-100 and YGPT-102 - the report model, and endpoints to submit and fetch reports
- YGPT-78 - the admin ticket system, including routing tickets to college or platform admins

From Docker containers use `http://moderation_svc:5000`. From the host machine
use `http://localhost:5057`. Through the gateway the API is at `/api/moderation/`.

## Database

`moderation_db` runs on host port 27022 and stores its files in
`moderation_svc/moderation_db_data/`. On startup the service creates two
collections, each with a unique index on `id`:

| Collection | Holds |
|---|---|
| `reports` | Reported messages (YGPT-100) |
| `tickets` | Admin tickets made from reports (YGPT-104) |

## API

| Method | Path | Result |
|---|---|---|
| `GET` | `/health` | `200` with `{"status": "healthy"}` |

When endpoints are added, fetching reports must be scoped by role: college
admins see their own college's reports and platform admins see every college's
(YGPT-102). See [admin roles](users.md#admin-roles).

## Environment

MONGO_URI, MONGO_DB_NAME
Connection to `moderation_db`.

## Tests

```sh
.venv-auth/bin/python -m pytest tests/test_moderation_svc.py -q
```
