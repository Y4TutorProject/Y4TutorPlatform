# Dashboard

The dashboard serves signed-in pages for student, tutor, lecturer, college
administrator and platform administrator activities. Login and registration have separate frontends.
The dashboard uses shared templates and static files, and coordinates with
backend services to display account information, tutors and messages.

## Architecture

```mermaid
flowchart LR
    browser[Browser] -->|Pages and dashboard requests| gateway[Nginx gateway]
    gateway --> dashboard[Dashboard service]
    dashboard -->|Session checks and tutor profiles| users[Users service]
    dashboard -->|Modules and eligible tutors| lms[LMS service]
    dashboard -->|Preference vectors| matching[Matching service]
    dashboard -->|Signed chat requests| messaging[Messaging service]
    dashboard -->|All colleges for platform admins| college[College service]
    browser -->|Academic and LMS actions through gateway| gateway
    gateway --> college
    gateway --> lms
    gateway --> users
```

The browser also uses shared JavaScript to call users, college and LMS APIs
through the gateway. The dashboard calls the matching service with supplied
vectors; matching does not fetch tutor profiles itself.

## Folder Structure

- `app.py` - creates the Flask app, configures shared templates and static files, and registers routes.
- `users_client.py` - checks authentication and forwards session information to upstream services.
- `messaging_client.py` - signs requests to messaging and forwards its session cookie.
- `sessions_client.py` - signs requests to the sessions, payments and reviews services.
- `clean_text.py` - cleans text data used by the dashboard.
- `process_preferences.py` - builds preference vectors and calls the matching service.
- `routes/` - contains route blueprints, role selection and dashboard rendering helpers.
- `templates/` - contains dashboard pages and partials.

## Templates

Files starting with `_` are partials intended for inclusion in other templates.
They are not rendered on their own.

### Base layouts

- `dashboard_base.html` - signed-in layout. It extends the shared `base.html` and adds the navigation bar (Dashboard, Messages, My account, role switcher, Sign out) and the content area that child pages fill via `dashboard_content`.

### Pages

- `student_dashboard.html` - student home ("Find your tutor"): the module list, the tutor results area, and the "Apply to be a tutor" panel with module search.
- `tutor_dashboard.html` - tutor home: teaching and learning preference cards, rating bars and edit actions. The cards sit side by side on desktop and stack on smaller screens.
- `platform_dashboard.html` - platform admin home: system overview, service status, college cards, tickets and platform admins. See [Platform dashboard](#platform-dashboard).
- `admin_dashboard.html` - college admin home, split into tabs. See [College admin dashboard](#college-admin-dashboard).
- `lecturer_dashboard.html` - assigned teaching modules and tutor application reviews.
- `lecturer_applications.html` - tutor application review page.
- `account.html` - account details (username, email) and the preference set for the active role (teaching for an active tutor, otherwise learning), with availability and location and an edit link carrying the matching `type`.
- `preferences.html` - one form for learning or teaching preferences: 0-10 sliders for the four styles, plus availability (morning, afternoon, evening, flexible) and location (in person, online, flexible) choices styled as buttons. The `type` query value selects which kind it edits, and the form shows that set's saved values.
- `help.html` - form to raise a ticket, and the user's own tickets. See [Help page](#help-page).
- `tickets.html` - every ticket a college or platform admin can see. See [Tickets](#tickets).
- `choose_username.html` - first-time username selection form.
- `messaging.html` - messaging page extending `dashboard_base.html`: chat list sidebar, conversation area, and message input. It opens a particular chat on load when the `openChat` parameter is set.

### Partials

- `_tutor_preferences.html` - teaching or learning preference card with accessible rating meters, an empty state and an edit link. Used by `tutor_dashboard.html`.
- `_preferences_summary.html` - older preference summary partial; no current dashboard template includes it.
- `_academic_management.html` - the **Courses and modules** and **People** tabs, each with its lists beside the forms that change them.
- `_csv_upload.html` - admin CSV upload forms for modules and users, with a preview table.
- `_lms_settings.html` - admin form to save the college's LMS connection and run a sync.
- `_lms_imported_data.html` - admin table of the data imported from the LMS.
- `_tutor_reviews.html` - tutor application review controls used by lecturer pages.
- `_lms_profile.html` - LMS profile information partial; no current dashboard template includes it.

## Routes

Routes and rendering helpers live in `routes/`. `routes/__init__.py` registers
the route blueprints on the app. Dashboard routes use `@login_required` from
`users_client.py`, which redirects signed-out visitors to `/login`.

- `auth.py` - onboarding step `/choose-username`.
- `account.py` - `/account`, and `GET`/`POST /preferences` (`?type=learning` or `?type=teaching`). See [Preference saving](#preference-saving). Also holds `can_manage_college`, the check for admins who have a college.
- `dashboard.py` - `/dashboard` entry point, `/admin-dashboard`, `/lecturer-dashboard`, `/tutor-applications` and `POST /dashboard/switch/<role>`. The main entry point handles username, learning and tutor preference onboarding, then selects the tutor, student or admin view. Platform admins with no other dashboard go to `/platform-dashboard`. College admins can access `/admin-dashboard`; users with both student and tutor roles can switch between them.
- `student.py` - student view and `/get_tutors`, which fetches eligible tutors for a module, attaches matching scores and sorts the results.
- `tutor.py` - tutor view, plus `is_tutor` and `needs_teaching_preferences`. It defines no routes; `dashboard.py` and `account.py` call it.
- `admin.py` - college admin view. It defines no routes; `dashboard.py` calls it.
- `lecturer.py` - loads teaching modules and renders the lecturer dashboard. It defines no routes; `dashboard.py` and `student.py` call it.
- `roles.py` - selects the active student or tutor role and determines which roles can be switched.
- `platform.py` - `/platform-dashboard` for platform admins. It loads account counts and platform admins from the users service, every college from the college service, and checks each service.
- `help_tickets.py` - `/help` and, for admins, `/tickets`. See [Help page](#help-page) and [Tickets](#tickets).
- `pwa.py` - public manifest, service worker and PWA assets. See the [PWA guide](../setup/pwa.md).
- `messaging.py` - `/messages` (chat list) and `/getmessages` (opens or creates a chat with another user).
- `payouts.py` - what a tutor is owed, setting up payouts and taking money out. See [Payouts](#payouts).
- `sessions.py` - requesting, accepting, paying for and cancelling sessions. See [Sessions](#sessions).
- `reviews.py` - leaving a review after a completed session, the sessions still to review and the reviews about someone. See [Reviews](reviews.md#dashboard-routes).

## Role switching and preferences

A user with both `student` and `tutor` account roles can select **Switch to tutor
role** or **Switch to student role** in the navigation. On mobile, the button is
labelled **Tutor** or **Student**. The switch submits a CSRF-protected POST to
`/dashboard/switch/<role>` and saves the choice in the dashboard session.
Unavailable roles return HTTP 403. Without a valid saved choice, tutor takes
priority over student.

Approved tutor membership in any module grants the account's tutor role on its
next login or authenticated request. The student role is retained, so existing
approvals also enable switching. See [account role reconciliation](users.md#tutor-account-roles).

Tutors who have not completed teaching preferences go to
`/preferences?type=teaching` before entering their dashboard. They can edit those
ratings from the teaching card afterwards. **My account** shows teaching
preferences while the active role is tutor and learning preferences otherwise; its
edit link opens `/preferences?type=<kind>` for the set shown.

### Preference saving

The preferences form is a normal HTML form that posts to `/preferences?type=<kind>`
with the dashboard CSRF token; JavaScript only updates the slider values shown.
The dashboard then makes the calls to the users service, so the browser never
posts preferences to it. `users_api_json_request()` in `users_client.py` forwards
the user's session cookie and fetches a users-service CSRF token for each PUT.

The route compares the submitted values with the user's saved set and calls only
the routes for what changed: `/users/me/preferences/styles/<kind>`,
`/availability/<kind>` or `/location/<kind>` or `/budget/<kind>`. Changing only availability makes a
single availability call. During onboarding all three are saved. Ratings must be
0-10, availability `morning`, `afternoon`, `evening` or `flexible`, and location
`in_person`, `online` or `flexible`; invalid input re-renders the form with HTTP 400. Upstream errors
show the users service's message, a 401 redirects to `/login`, and an
unreachable service returns 503. On success the user goes to the next onboarding
step or back to `/preferences` with a confirmation. See the
[users API](users.md#preferences).

The dashboard uses `dashboard_theme.css` for the shared palette and controls,
with `tutor_dashboard.css` for the preference cards. Mobile navigation and safe
area spacing come from `pwa/mobile.css`.

## Tutor matching

For `/get_tutors`, the dashboard obtains eligible tutor IDs from the LMS
service and their profiles from the users service. It aligns the student's
learning preferences and tutors' teaching preferences by sorted key, using
zero for missing values, then sends the vectors to the matching service.
Tutor IDs whose profiles return 404 are skipped, so one unavailable profile
does not hide other tutors. Returned scores are attached to profiles. For handled matching
failures, the dashboard logs the failure and returns tutors without scores.

Each tutor also gets `rating`, their students' reviews as `count` and `average`, from one
`POST /ratings` call to [reviews_svc](reviews.md). Tutors are sorted by their match, moved a
little by their reviews (decision 039): a 3-star average moves nothing, and a 5-star or
1-star average moves a tutor up or down by up to 10 points as reviews add up, under 2 points
for one review. The match shown to students is not changed. If reviews_svc can't be
reached, tutors have no `rating` and are sorted by match only.

Each tutor card shows the rating, such as "★ 4.3 out of 5 · 12 reviews", or "No reviews
yet". **Read reviews** opens the reviews on the card, loaded from
`GET /users/<id>/reviews?as=tutor` the first time: stars, the reviewer, the date and the
comment, newest first.
See [Matching system](matching-system.md) for the ranking algorithm and API.

Shared JavaScript is stored in `frontend_shared/static/`.

## Platform dashboard

`/platform-dashboard` is for `platform_admin` accounts; other accounts get HTTP
403. Platform admins see a **Platform** link in the navigation.

- **System overview** - account counts by role, suspended accounts, the
  number of colleges and active colleges, from the users service's
  `/platform/summary`, and tickets with no college from the moderation
  service's `/tickets/summary`.
- **Services** - whether each service answers at `/health`. Any response counts
  as reachable; only a failed connection shows **Unreachable**.
- **Colleges** - a card for each college from the college service's
  `/platform/colleges`, with its status, email domain, account, student and
  tutor counts, and how many of its tickets are open and escalated.
- **Platform admins** - the current list and a form to create another. The form
  posts to the users service's `/platform/admins` from the browser
  (`frontend_shared/static/platform_admin.js`).

If a service fails, its section says it is unavailable and the rest of the page
still loads. A 401 from any lookup sends the browser to `/login`.

If the moderation service cannot be reached, the college cards say ticket counts
are unavailable.

## Tickets

`/tickets` is linked as **Tickets** in the navigation for college admins and
platform admins; other accounts get HTTP 403. Its script,
`frontend_shared/static/tickets.js`, calls the
[moderation service](moderation.md#tickets) from the browser through the
gateway, and gets a CSRF token from `/api/users/auth/csrf` before each change.

The list holds tickets made from reports and [help tickets](#help-page) people
raised themselves. College admins see every ticket in their college, and the
ones they raised with platform admins. Platform admins see every ticket from
every college, with the college's name. Tickets marked **With college** are
read-only for them until the college escalates. The list shows every status at
first, and **Show** filters it.

Selecting a ticket shows who was reported, each report with its reason,
details and a copy of the message, and the internal notes. Admins who can act
on it can add a note, start working on it, dismiss or resolve it, and college
admins can escalate it. Resolving can also warn the reported user, stop
them sending messages for 1, 7 or 30 days, or suspend their account after a
confirmation. Platform admins can also remove tutor status or ban them. Help tickets show their messages instead of reports, and
have a reply box in place of these options. Reports also show
**Report history**, the other tickets about the same person, which can be opened
from there. Escalated tickets stay visible to the college but cannot
be changed there.

Below the tickets, **Muted users** lists everyone muted in the admin's college, or
in every college for platform admins. Admins can open the ticket or unmute the
person early. A second list shows suspended and banned people and removed tutors,
with a button to undo each one if the admin is allowed to.

## College admin dashboard

Badges at the top of `/admin-dashboard` show the total courses, modules and
assignments, adding what was imported from the college system to what was added by
hand or CSV. Imported enrolments count as assignments. Moodle departments and year
categories do not count as courses. If either total cannot be loaded, the badges show
a dash. Below them, the page shows one section at a time (`frontend_shared/static/admin_tabs.js`):

| Tab | Address | Contents |
|---|---|---|
| Courses and modules | `#courses` | Courses with their modules, and forms to create them |
| People | `#people` | Assignments and people added by CSV, with a search and 25 shown at a time, and the form to assign a user |
| CSV upload | `#csv` | Module and user uploads |
| College system | `#lms` | The LMS connection and imported data |
| Tutor applications | `#applications` | Applications for manually managed modules. The tab shows how many are waiting |

The links to `admin_dashboard.css`, `academic_admin.js` and `lms_catalog.js` have a version, `v`, so the
service worker does not serve an old copy with the new page. Change it when changing
one of them.

## Notices from admins

`moderation_notices.js` is loaded by `dashboard_base.html`. It shows the signed-in
user's unread warnings and current mute under the navigation on every page. If
moderation is unavailable, the page loads without them.

## Notifications from other services

payments_svc and reviews_svc send their notifications to `POST /internal/notifications`, signed
with `NOTIFICATIONS_SHARED_SECRET` in `X-Service-Signature`, as only the dashboard calls
notification_svc (decision log entries 038 and 041). It takes `key`, `type`, `recipientId`,
`role`, `payload` and `retry`. The route is in `routes/service_notifications.py` and needs no
CSRF token.

It only passes on `review_requested`, `review_received`, `payment_received`, `tip_received`,
`refund_issued` and `payout_sent`, each to the roles that type is for and with only the payload
values it uses. It then sends it as the dashboard's other notifications are, with the key added
to the payload as `ref`, which isn't shown.

notification_svc saves a notification before emailing it, so if the email fails or is slow, the
service tries again with `retry: true`. The dashboard then looks for the key in the person's 20
newest notifications first. If it is there, it answers `200` with `alreadySent` and sends nothing,
so nobody gets the same notification twice. In that case the email is not tried again.

| Answer | Means |
| --- | --- |
| `201` | Sent |
| `200` | Already saved by an earlier try |
| `400` | Refused here or by notification_svc. Not tried again |
| `401` | Not signed with the shared secret. Tried again, so set the secret |
| `502` | notification_svc is down. Tried again |

## Help page

`/help` is linked as **Help** in the navigation. Students raise tickets with
their college admins there, and college admins raise them with platform admins.
The page lists the user's own tickets with their status and replies. Platform
admins have nobody to ask, so they are sent to `/tickets`.

Its script, `frontend_shared/static/help.js`, calls the
[moderation service](moderation.md#help-tickets) from the browser. Replies and
status changes appear when the page loads or a ticket is opened; there are no
notifications yet.

## Sessions

Students and tutors work with sessions inside the pages they already use:

- **Student dashboard:** each tutor card has **Request session** beside **Message tutor**.
  The student's sessions are listed below the tutors, where they pay or cancel.
- **Messages:** a student sees **Request session** in the chat heading. If they already have
  a request or an upcoming session with that person, its status is shown instead.
- **Tutor dashboard:** a list where the tutor views requests from students for their modules, and can accept a request or decline it. Tutor can also view upcoming sessions and their status as well as proposals responses from students.

`dashboard_svc/routes/sessions.py` checks who is asking, and that the tutor is approved for
the student's module, then calls the [sessions](sessions.md) and [payments](payments.md)
services. The price always comes from the saved request, not the student's browser.

Before booking, the request form and the question shown when the student selects **Pay** tell
them the [cancellation rules](payments.md#cancellation-fee): a full refund within 14 days of
booking, and after that a cancellation fee or, less than 24 hours before the start, a late
cancellation fee. The **Pay** question gives the two amounts for that price as one line each,
without the parts that make them up. A booked session
says until when it can be cancelled for free, and **Cancel session** says what will be refunded
first. The sign-up terms and conditions (YGPT-169) need to say the same.

On a request that isn't booked yet, a tutor sees what other tutors rated the student, such as
"Rated 4.3 out of 5 by tutors · 3 reviews", or that the student has no reviews from tutors
yet. `/sessions/mine` adds it as `otherRating` to the tutor's side only, and leaves it out if
reviews_svc can't be reached.

During a session's dispute period, a student can select **Report a problem** and say what
went wrong. This opens a [session dispute](moderation.md#session-disputes) that holds the
payment. The tutor then has 24 hours to select **Accept and refund**, or **Reject** with a
reason, which passes it to the college's admins.

Both people see the payment is on hold and, later, what was decided. They follow the ticket
and reply on the **Help** page. Admins decide it from their **Tickets** tab.

After a completed session, a student can select **Tip your tutor**, enter €1 to €100 and pay
on Stripe's page. `POST /sessions/<id>/tip` checks they are the session's student and it is
completed. Both people then see the tip on the session, and the tutor sees it in
[Payouts](#payouts) apart from their sessions.

Once a session is completed, the student and the tutor are each asked to review the other
until its [review window](reviews.md#review-windows) closes. The top of the sessions list says
how many are waiting, and each one has **Review your tutor** or **Review your student**. The
form opens on the session: 1 to 5 stars, each with a word from Poor to Excellent, and an
optional comment of up to 1000 characters with a count. Sending without a rating says to
choose one. After sending, the session says "Thanks, your review was sent." The list comes
from `GET /reviews/pending`. If reviews_svc can't be reached, the sessions still show,
without the review buttons.

If a student's bank disputes a payment, both people see it is on hold, and later whether the
bank took it back. A tutor who owes money after a lost chargeback is told how much in Payouts.
Admins see each person's refund history on dispute tickets and on
[automatic refund tickets](moderation.md#automatic-refund-tickets).

While a student's account is under review, their upcoming sessions show as on hold. A tutor sees
**Do not attend** on a held session from 72 hours before, and a line at the top of the list says
how many. Once the student is let back in, they select **Continue as planned**, **Reschedule** or
**Cancel session** on each one, and cancelling refunds them in full. See
[account review](sessions.md#account-review-after-a-chargeback).

On any booked session that has not started, either person can select **Reschedule** and choose
a new start time. The session keeps its length. The other person selects **Accept new time**,
**Propose another time** or **Decline new time**, and the person who asked can take it back.
The dashboard routes are `POST /sessions/<id>/continue`, `/sessions/<id>/reschedule` and
`/sessions/<id>/reschedule/answer`, each sent as the signed-in person.

When a student selects **Cancel session**, they are asked first if they would rather reschedule
for free: **Reschedule instead**, **Cancel anyway** or **Back**. A tutor answering a new time can
select **Accept at a new price**. The student then sees **Accept and pay** for a higher price,
which `POST /sessions/<id>/reschedule/pay` sends to Stripe's page, or **Accept new time** for a
lower one, or **Keep the original time**.

After a late cancellation the tutor sees **Let it go**, which calls `POST /sessions/<id>/refund`,
or **Ask for part of the payment**, which opens a [session dispute](moderation.md#session-disputes).
Admins deciding one can give the tutor at most half the price.

`_sessions.html` and `sessions.js` show the list, and refresh it while a booking or refund is
in progress. `_request_session.html` and `session_request.js` are the request form and the
button in Messages. Scheduling (YGPT-34) can reuse the same routes.

### Cancellation rules and the law

This is not legal advice, and needs checking before the platform is used for real. EU and Irish
consumer law give 14 days to cancel a service bought online, so cancelling in that time is
always refunded in full. A fee that only passes on the card fee could count as a card
surcharge, which is not allowed, so the fixed fee is the same whatever the student paid with.
The terms and conditions agreed at sign-up (YGPT-169) need to set out both, and how to cancel.

### Payouts

Below their sessions, tutors see what they can take out and each charge on it, then their
past payouts. `_payouts.html` and `payouts.js` show it, and `routes/payouts.py` only allows
tutors. The rules are in the [payments service](payments.md#payouts).

### Session test buttons

With `DEV_MODE=true` in `.env`, the student or tutor also sees:

- **Test: complete now** on a booked session, instead of waiting for its end time.
- **Test: skip dispute period** on a completed one, instead of waiting 24 hours.
- **Test: pay out as if the 15th** beside the tutor's payout button, for the monthly payout.

The sessions and payments services refuse these when `DEV_MODE` is off. Restart the
dashboard, sessions and payments containers after changing it.
