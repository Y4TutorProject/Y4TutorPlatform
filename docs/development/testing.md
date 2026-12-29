# Testing and quality

Python tests cover service logic using mocked MongoDB, HTTP responses and email delivery. JavaScript tests cover browser-side logic. Check the running Compose stack separately for complete user flows.

## Pull request checks

`.github/workflows/tests.yml` runs the Python, matching service and JavaScript
tests on every pull request and on pushes to `main`. A failing test fails the
check.

Tests that already failed when the workflow was added are skipped, so only new
failures are reported. The Python ones are listed in
`.github/known-test-failures.txt`; the others are named in the workflow. When you
fix one, remove its line so it is checked from then on. Do not add new failures
to the list. To run the Python tests the same way, use the setup below and:

```sh
PYTHONPATH=dashboard_svc .venv-auth/bin/python -m pytest tests -q @.github/known-test-failures.txt
```

## Documentation checks

```sh
.venv-docs/bin/python scripts/check_docs.py
```

This runs formatting, Markdown, YAML, Mermaid syntax, strict MkDocs and generated local-link checks. Install Node.js 22.12 or later and run `npm ci` first; see the [documentation workflow](docs-workflow.md).

## Python service tests

Set up a Python 3.12 environment:

```sh
python3.12 -m venv .venv-auth
.venv-auth/bin/python -m pip install -r users_svc/requirements-dev.txt -r dashboard_svc/requirements.txt -r messaging_svc/requirements.txt -r payments_svc/requirements.txt
export SESSION_SECRET=local-test-session-secret
PYTHONPATH=dashboard_svc .venv-auth/bin/python -m pytest tests -q
```

The messaging requirements are needed for the messaging and message report
tests, which import `flask_socketio`. Without them those tests fail with
`ModuleNotFoundError: No module named 'flask_socketio'`. If `.venv-auth` already
exists, run only the `pip install` line again.

`PYTHONPATH=dashboard_svc` allows the dashboard's local imports to resolve. Set
`SESSION_SECRET` in the test environment for dashboard tests, for example
`export SESSION_SECRET=local-test-session-secret`. Use Python 3.12 with scrypt
support; older system Python builds may fail during password hashing.

`tests/test_account_settings.py` imports the old `dashboard.app` path. To run the remaining tests while that collection error is being fixed:

```sh
PYTHONPATH=dashboard_svc .venv-auth/bin/python -m pytest tests --ignore=tests/test_account_settings.py -q
```

Record the excluded file with the result.

Matching uses its own environment:

```sh
python3.12 -m venv .venv-matching
.venv-matching/bin/python -m pip install -r matching_svc/requirements.txt
.venv-matching/bin/python -m pytest matching_svc/tests -q
```

| Area | Test files under `tests/` |
| --- | --- |
| Signup, sessions and colleges | `test_auth.py`, `test_college_auth.py` |
| LMS validation and imports | `test_lms_security.py`, `test_lms_import.py`, `test_lms_sync.py`, `test_lms_mapping.py` |
| Academic records and CSV | `test_academic_catalog.py`, `test_manual_academics.py`, `test_csv_import.py` |
| Student data and preferences | `test_student_moodle.py`, `test_account_page.py`, `test_learning_preferences.py`, `test_stored_preferences.py`, `test_dashboard_preferences.py` |
| Module tutor account roles | `test_module_account_roles.py` |
| Admin roles and college scoping | `test_platform_admin.py`, `test_platform_dashboard.py` |
| Tutor lookup and PWA | `test_dashboard_tutors.py`, `test_pwa.py` |
| Messaging, files and message reports | `test_message_send.py`, `test_message_receipt.py`, `test_messaging_file_upload.py`, `test_messaging_file_download.py`, `test_messaging_file_encryption.py`, `test_message_report.py` |
| Moderation reports, tickets and suspension | `test_moderation_svc.py`, `test_moderation_tickets.py`, `test_suspend_user.py` |
| Warning, muting, banning, tutor removal and who can undo them | `test_moderation_actions.py`, `test_can_moderate.py`, `test_message_mute.py`, `moderation_actions_ui.test.cjs` |
| College admin dashboard | `admin_tabs_ui.test.cjs`, `academic_admin_ui.test.cjs`, `csv_upload_ui.test.cjs`, `lms_catalog_ui.test.cjs` |
| Help tickets | `test_help_tickets.py`, `test_help_page.py`, `help_ui.test.cjs` |
| Session requests, sessions, and where they appear | `test_sessions_svc.py`, `test_dashboard_sessions.py`, `sessions_ui.test.cjs` |
| Payments, refunds and webhooks | `test_payments_svc.py` |
| Review windows, reviews and who can review | `test_reviews_svc.py` |
| Asking for a review, and the review form | `sessions_ui.test.cjs` |
| Ratings on tutors and requests, and how they move tutors in the list | `test_dashboard_tutors.py`, `test_dashboard_sessions.py`, `test_dashboard_ui.js`, `sessions_ui.test.cjs` |
| Dashboard review routes | `test_dashboard_reviews.py` |
| Reporting and hiding reviews, and automatic review tickets in moderation | `test_review_moderation.py` |
| Tutor payouts | `test_payouts.py`, `payouts_ui.test.cjs` |
| Notifications from payments and reviews, and the dashboard route that passes them on | `test_payments_notifications.py`, `test_reviews_notifications.py`, `test_dashboard_service_notifications.py` |
| Session disputes | `test_disputes.py`, `test_help_tickets.py`, `moderation_actions_ui.test.cjs`, `help_ui.test.cjs` |
| Chargebacks and refund watch | `test_chargebacks.py`, `test_refund_watch.py`, `test_help_tickets.py`, `moderation_actions_ui.test.cjs` |
| Tips | `test_tips.py`, `test_dashboard_sessions.py`, `sessions_ui.test.cjs`, `payouts_ui.test.cjs` |

Tutor account-role tests cover existing approvals, login and authenticated-request
promotion, preservation of student access, college boundaries, service-token
validation, unavailable lookups and the five-minute limit between lookups. Account and dashboard preference tests check
that profiles show learning preferences and the tutor dashboard keeps teaching
and learning cards with edit links.

Admin role tests cover the platform admin script, signup rejecting the role,
the platform API routes, and HTTP 403 for other colleges' admins and platform
admins on college admin academic, user directory and LMS routes. Platform
dashboard tests cover the overview, college cards, unavailable services and
access for other roles.

## JavaScript checks

Use Node.js 18 or later:

```sh
node --test tests/*.test.cjs tests/test_dashboard_ui.js
```

These tests use DOM test doubles for forms, CSRF, admin screens, tutor applications, sign-out and PWA caching. Inspect failures against the intended UI before changing assertions.

`tests/pwa_browser.cjs` runs Playwright checks against the app in Chrome. Device installation and phone behaviour need testing on Android and iPhone.

## Measuring coverage

Install `pytest-cov` and run:

```sh
.venv-auth/bin/python -m pip install 'pytest-cov>=7,<8'
PYTHONPATH=dashboard_svc .venv-auth/bin/python -m pytest tests --ignore=tests/test_account_settings.py --cov=users_svc --cov=registration_svc --cov=college_svc --cov=lms_svc --cov=dashboard_svc --cov-report=term-missing --cov-report=html
```

Open `htmlcov/index.html`. Save the revision, command, result and exclusions with the report. This command measures the listed Python services.

## Manual and usability testing

Test registration, verification, academic setup, tutor lookup and messaging with test accounts. Include denied requests and accounts from different colleges.

Ask another person to follow the setup guide and complete tasks without explaining every click. Record the expected result, actual result, where they needed help and any follow-up changes.
