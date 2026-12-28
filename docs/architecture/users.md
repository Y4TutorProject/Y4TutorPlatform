# Users and registration

`registration_svc` handles signup and email verification. `users_svc` handles
login, logout and sessions. Both use the `users_db.users` MongoDB collection.

## Setup

Set these in `.env`, then run `docker compose up -d --build`:

- `SECRET_KEY`: at least 32 random characters.
- `SESSION_COOKIE_SECURE=false` for local HTTP; `true` with HTTPS.
- `PUBLIC_BASE_URL=http://localhost:8080` for verification links.
- `COLLEGE_SYNC_TOKEN`: the same service token used by the college, LMS and sessions services.
- `NOTIFICATION_USER_LOOKUP_TOKEN`: a separate token shared with the notification service for internal email lookups.
- `LMS_API_URL`: the internal LMS API base URL; Compose sets `http://lms_svc:5000`.

Generate a secret with:

```sh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

Open the app at <http://localhost:8080> and Mailpit at <http://localhost:8025>.
Registration sends mail to `mailpit:1025` inside Compose.

## Signup

At `/signup`, choose student or college administrator:

- Students must select an active college and use its student email domain.
- Administrators create an account first, then register their college after
  verifying their email and signing in.

The API accepts `email`, `password`, `account_type` and an optional `username`.
`account_type` is `student` or `college_admin`; students also need `college_id`.
Passwords are 9–128 characters. Usernames are 3–30 letters, numbers or underscores
and are saved in lowercase. The signup form offers an optional username; if omitted,
a temporary name is generated and the user chooses their username on first sign-in. Emails and usernames are trimmed and lowercased.
Client-supplied roles, status and verification flags are ignored.

New accounts cannot sign in until their email is verified. Verification links
expire after one hour and work once. Resends have a one-minute cooldown.
Existing accounts keep their previous access.

## API

Use the gateway prefixes below. Direct development ports are 5050 for
registration and 5051 for users.

Registration (`/api/registration`):

- `GET /auth/csrf`
- `POST /auth/signup`
- `POST /auth/verify-email` — body: `{ "token": "..." }`
- `POST /auth/resend-verification` — body: `{ "email": "..." }`

Users (`/api/users`):

- `GET /auth/csrf`
- `POST /auth/login`
- `POST /auth/logout`
- `POST /auth/verify` — session and CSRF check used by the college service.
- `GET /users/me`
- `PUT /users/me/preferences/styles/<role>` — saves all four style ratings.
- `PUT /users/me/preferences/availability/<role>` — saves availability.
- `PUT /users/me/preferences/location/<role>` — saves location.
- `PUT /users/me/preferences/budget/<role>` — sets or clears an optional budget.
- `POST /users/me/college` — links an administrator to their own college.

POSTs and PUTs need `X-CSRFToken` from the receiving service and its session cookie.
Use the new token returned after login or logout. Registration and users have
separate session cookies. Passwords are stored as scrypt hashes.

Errors: 400 invalid input or CSRF, 401 invalid login/session, 403 denied access,
409 duplicate account or membership conflict, 503 service unavailable.

## Signed-in pages

The dashboard service owns `/dashboard`, `/admin-dashboard`, `/account`, and
`/preferences`, and `/choose-username`, including their templates and `/dashboard/static/` assets.
`/dashboard` selects the college admin, student, or tutor view using roles returned
by the users API. College admins see connection and synchronization settings;
students select a module to find tutors; tutors see teaching and learning preference cards.
`/admin-dashboard` requires the `college_admin` role and a registered college.
The users frontend serves `/login`; authentication and preference APIs remain in
the users service. Both frontends preserve the session cookie and browser user
agent when authenticating through the gateway.

## Tutor account roles

`users_svc/module_roles.py` checks module tutor membership for active accounts
that do not already have the tutor role. It runs at login and when loading an
account for an authenticated request, so approvals made before this feature
also take effect without a new application.

The users service sends a GET to the LMS service at
`/internal/college/<college_id>/users/<user_id>/module-roles`, with
`X-College-Sync-Token`. The endpoint requires the configured service token and
checks tutor membership for that college and user. It returns `{"tutor": true}`
when at least one matching membership has the tutor role; it does not call back
to the users service to authenticate the request.

A positive result atomically adds `tutor` to the account's roles, preserving
`student` and other existing roles. A missing token, missing college or failed
lookup leaves the account unchanged; student access remains available and a
later authenticated request retries the lookup. Existing tutor accounts skip
this check.

Each account is looked up at most once every five minutes
(`RECHECK_SECONDS`), counting the lookup at login. A dashboard load makes the
LMS, college and moderation services check `/users/me` together. Looking up the
LMS on each of those checks filled the LMS workers with requests waiting on the
users service, and they all timed out. A new tutor approval therefore shows
within five minutes, or straight away after signing in again. This reconciliation only grants tutor access; it does not revoke an
existing tutor role when memberships are removed.

Users with both roles can switch dashboards through the navigation. The tutor
dashboard requires teaching preference setup before entry. **My account** shows
learning preferences for either active role; teaching preference editing is on
the tutor dashboard at `/preferences?type=teaching`.

## Admin roles

There are two admin roles:

- `college_admin` - manages one college: its academic records, CSV imports,
  LMS connection, users and tutor applications. Every college admin route
  checks that the college's `admin_id` is the signed-in account, so an admin
  of another college, or an account with the role but no ownership, gets HTTP 403.
- `platform_admin` - manages the platform across all colleges. It will handle
  escalated moderation reports and platform bans (YGPT-73). It does not grant
  college admin access; college admin routes return HTTP 403 for it.

Platform admin cannot be chosen at signup. Create the first one with the
script, which writes to the users database (`MONGO_URI` defaults to the local
Docker database):

```sh
.venv-auth/bin/python scripts/make_platform_admin.py admin@example.com --username platform_admin
.venv-auth/bin/python scripts/make_platform_admin.py admin@example.com --remove
```

If no account uses the email, the script asks for a password and creates a
verified account with only the `platform_admin` role and no college. Without
`--username`, the username is the part of the email before the @. If the
account already exists, the script adds the role and keeps its other roles.

After that, platform admins can create more from the
[platform dashboard](dashboard.md#platform-dashboard). New platform admin
accounts skip username and preference onboarding and can sign in straight away.

When an account has the role, `platform_admin` is the `active_role` returned at
login. In the dashboard, `is_platform_admin` in `routes/account.py` checks for
the role, next to `can_manage_college`.

### Platform API

These routes require `platform_admin` and return HTTP 403 for other accounts:

- `GET /platform/summary` - account counts by role and status, and per college.
- `GET /platform/admins` - every platform admin's ID, username, email and status.
- `POST /platform/admins` - creates a platform admin from `email`, `username` and
  `password`, using the signup rules. Needs a users-session CSRF token. Returns
  201, 400 for invalid details or 409 for a taken email or username.

### Restricting accounts

The moderation service calls these when an admin resolves a ticket or undoes an
action. Each `POST` needs a users-session CSRF token.

| Route | Effect |
|---|---|
| `POST /users/<user_id>/suspend` | Sets the status to `suspended`. Returns 409 if the account is banned |
| `POST /users/<user_id>/ban` | Sets the status to `banned`. Platform admins only |
| `POST /users/<user_id>/reinstate` | Lifts a suspension or ban. Only platform admins can lift a ban |
| `POST /users/<user_id>/remove-tutor` | Removes the tutor role and sets `tutor_removed`. Platform admins only |
| `POST /users/<user_id>/restore-tutor` | Gives the tutor role back. Platform admins only |
| `GET /users/<user_id>/can-moderate` | Checks the rules below without changing the account, before a warning or mute |
| `GET /users/restricted` | Suspended, banned and removed-tutor accounts the admin can see, and what they can undo |

| Signed-in account | Can act against |
|---|---|
| `platform_admin` | Any account except platform admins |
| `college_admin` | Students and tutors in their own college. Other colleges' accounts return 404; admins return 403 |
| Anyone else | Nobody (403) |

Nobody can act against their own account. A suspended or banned account is signed
out on its next request and cannot sign in. The account is kept, so its email
address cannot be used to sign up again.

While `tutor_removed` is set, [module approvals](#tutor-account-roles) do not give
the role back. The LMS service leaves the person out of tutor lists and refuses
new tutor applications. It reads the removed tutors from
`/internal/college/<college_id>/removed-tutors` with `X-College-Sync-Token`.

The sessions service uses the same token to read
`/internal/users/<user_id>/restrictions` before
[booking a session](sessions.md#suspended-banned-and-removed-people).

The moderation service uses it to `POST /internal/users/<user_id>/review` after a
[chargeback](moderation.md#automatic-refund-tickets). This suspends the account while
admins look into it, and leaves a banned account banned. It has no CSRF check, because
only services call it.

## Username selection

Signup with a username sets `username_completed` to true. Signup without one
sets it to false, so login, dashboard, account and preference visits lead to
`/choose-username` before preference or college setup. Existing generated `user_<20 hexadecimal digits>`
usernames also prompt when no completion flag is stored; existing chosen names
continue normally.

`POST /api/users/users/me/username` accepts `{"username": "chosen_name"}` and
requires the signed-in users session and its CSRF token. It normalizes the name,
uses the database's unique index to reject duplicates with HTTP 409, and atomically
marks username selection complete. It only changes the current user's initial
username; a repeated identical submission is safe.

## Preferences

Each user has two preference sets, `learning` and `teaching`. Each set holds:

- `styles` — a rating from 0 (no preference) to 10 (strong preference) for
  `visual`, `auditory`, `reading_writing` and `kinesthetic`. Equal ratings are allowed.
- `availability` — `morning`, `afternoon`, `evening` or `flexible` (default `flexible`).
- `location` — `in_person`, `online` or `flexible` (default `flexible`).

Account responses return them nested:

```json
{"preferences": {
  "learning": {"styles": {"visual": 5, "auditory": 3, "reading_writing": 4, "kinesthetic": 8},
               "availability": "evening", "location": "online"},
  "teaching": {"styles": {}, "availability": "morning", "location": "online"}
}}
```

`learning_preferences_completed` and `teaching_preferences_completed` show
whether each set's styles have been saved. Public profiles include both sets.

New accounts complete learning preference onboarding at `/preferences` after
email verification and their first sign-in. Saving all four style ratings sets
`learning_preferences_completed` to true. Incomplete setup is shown again on the
next sign-in or dashboard visit. Existing accounts without the completion field
retain access without mandatory onboarding. College administrators continue to
college registration after preference setup if they have not yet registered
their college.

Each element has its own route, so editing one does not rewrite the others.
`<role>` is `learning` or `teaching`. All require a signed-in session and a
CSRF token, and update only the current account:

| Route | Body |
|---|---|
| `PUT /users/me/preferences/styles/<role>` | `{"preferences": {"visual": 5, "auditory": 3, "reading_writing": 4, "kinesthetic": 8}}` — all four scores |
| `PUT /users/me/preferences/availability/<role>` | `{"availability": "evening"}` |
| `PUT /users/me/preferences/location/<role>` | `{"location": "in_person"}` |
| `PUT /users/me/preferences/budget/<role>` | `{"budget": 25.5}` to set, or `{"budget": null}` to clear |

Budgets must be non-negative finite numbers or `null`; each is stored separately
for learning and teaching preferences. Invalid roles, values or scores return 400.
The dashboard's `/preferences` form
calls these routes from the server; see [Dashboard](dashboard.md#preference-saving).

The users service can save learning preference scores for an existing user:

```python
user = users_service.set_learning_preferences(user_id, {
    "visual": 5,
    "auditory": 3,
})
```

Supported keys are `visual`, `auditory`, `reading_writing`, and `kinesthetic`,
or their `LearningTeachingStyles` enum members. Scores must be integers from 0 to 10 inclusive.
Unspecified scores keep their current values and default to zero for new or
legacy accounts. Invalid input raises `ValueError`; an unknown user returns
`None`. Scores are saved to MongoDB and included in public user details.
`set_teaching_preferences(user_id, scores)` works the same way for teaching.
`set_availability(user_id, role, value)` and `set_location(user_id, role, value)`
update those elements; invalid values raise `ValueError`.

## Tests

```sh
python3.12 -m venv .venv-auth
.venv-auth/bin/python -m pip install -r users_svc/requirements-dev.txt
.venv-auth/bin/python -m pytest tests/test_auth.py tests/test_college_auth.py tests/test_platform_admin.py -q
```

Tests use mocked MongoDB and email delivery. The live Mailpit test is in
`tests/gateway_smoke.py`.

Public deployment still needs HTTPS, login/signup rate limits and a production
WSGI server for the APIs.
