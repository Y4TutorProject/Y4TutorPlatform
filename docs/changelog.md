# Changelog

## Unreleased

- Added signed, replay-protected student-request authorization and module-scoped tutor reads; documented the service and decision log entry 042.
- Documented notifications from payments and reviews: booked sessions, tips, refunds, payouts, review requests and new reviews, sent through the dashboard's `/internal/notifications` route without duplicates, `NOTIFICATIONS_SHARED_SECRET` and decision log entry 041.
- Documented the Reviews section on the profile, with the reviews about you and Report on each.
- Documented reporting reviews, admins hiding a reported review when resolving its ticket, automatic tickets for people who get or give many low reviews, their settings and decision log entry 040.
- Documented ratings on tutor cards and reading a tutor's reviews, a student's rating on tutors' requests, the ratings call to reviews_svc, and decision log entry 039 on how reviews move tutors in the list.
- Documented the shorter cancellation terms shown before paying: the cancellation fee and the late cancellation fee, without their parts.
- Documented asking the student and tutor for a review after a completed session, and the review form on the sessions list.
- Documented the review API: the review fields, who can review and until when, the dashboard routes and the dashboard secret for reviews_svc.
- Added the reviews service guide: review windows opened by completed sessions, their settings and ports.
- Documented tutors disputing late cancellations for at most half the price or letting them go, offering students a free reschedule before they cancel, tutors changing the price of a new time, paying a higher price, late cancellation counts in refund history and decision log entry 036.
- Documented the cancellation fee the platform keeps after the 14-day cooling-off period, the fixed fee, removing the tutor's late refund dispute, the rules shown before booking and decision log entry 035.
- Documented holding a student's sessions during an account review, the 72-hour notice to tutors, the student's choice once let back in with a full refund if they cancel, rescheduling any session, the cancellation rules shown before booking, notes on the 14-day right to cancel and decision log entry 034.
- Documented chargebacks, putting the student's account under review and closing it from the ticket, money owed back by tutors, automatic refund tickets, refund history for admins and decision log entry 033.
- Documented tips after a session, how they are paid out with no platform share and decision log entry 032.
- Documented the tutor accepting or rejecting a complaint before admins see it, and both people replying on the ticket.
- Documented session disputes, partial refunds after a dispute and decision log entry 031.
- Documented tutor payouts, the order charges are taken in and decision log entry 030.
- Documented requesting, accepting and paying for a session, refunds, the platform fee and decision log entry 029. Removed the session test controls.
- Added the payments service guide, API reference, setup values and decision log entry 027.
- Documented the tabs on the college admin dashboard.
- Documented the account check when booking, cancelling sessions after a ban or tutor removal, and decision log entry 026.
- Documented bans, removing tutor status, undoing restrictions and decision log entry 025.
- Documented warning and muting reported users, notices from admins, the mute check in messaging and decision log entry 024.
- Added the messaging requirements to the Python test setup, and listed the messaging, moderation, ticket, suspension and sessions test files.
- Documented moderation tickets, the Tickets section on both admin dashboards, account suspension and decision log entry 020.
- Rewrote setup and service documentation.
- Added architecture diagrams, testing instructions and recovery runbooks.
- Added Markdown, formatting, local-link and strict MkDocs checks.
- Added the documentation Actions workflow and Pages deployment configuration.
- Documented the five-minute limit on tutor role lookups and why it stops dashboard requests timing out.

## 2026-12-29

- Added student request service guide, API reference and decision log entries 043 and 044.

## 2026-12-28

- Added notifications service guide, API reference and decision log entry.

## 2026-11-30

- Updated the user preference object shape to have consistent top-level keys for both learning and teaching preferences, as per decision log entry 021.

## 2026-11-29

- Added the moderation service guide, decision log entry and health check API reference.
- Added moderation to the architecture overview, API overview and backup runbook.
- Documented the report record, the signed internal report API and `MODERATION_SHARED_SECRET`.
- Documented reporting messages from chat, the messaging report route and its moderation settings.
- Documented the encrypted copy of reported messages, `MODERATION_KEY` and decision log entry 019.
- Documented the admin report endpoints and how college and platform admins are scoped.
- Documented duplicate report checks, the hourly report limit and `MODERATION_REPORT_LIMIT`.
- Documented the college admin and platform admin roles and the platform admin script.
- Documented the platform dashboard, platform API routes and the college list for platform admins.
- Added the admin role decision log entry and test coverage notes.

## 2026-11-24

- Added the sessions service guide, API reference and decision log entry.
- Added sessions to the architecture overview, setup secrets and backup runbook.
- Documented the temporary session test controls on student tutor cards.

## 2026-11-21

- Updated messaging service documentation and file encryption guides.

## 2026-11-18

- Added Spectral OpenAPI linting to the documentation checks and fixed the missing matching request and response schemas.
- Added a nav coverage check that fails when a documentation page is missing from the MkDocs navigation or a navigation entry points to a missing file.
- Added user guides for college admin setup, student sign-up, tutor applications and lecturer reviews.

## 2026-11-16

- Documented automatic account tutor roles from module membership, including existing approvals and service-token configuration.
- Updated profile and tutor dashboard guides for learning-only profiles and themed teaching and learning cards.
- Documented mobile bottom navigation, role switching, account sign-out and conversation navigation.
- Added tutor role and preference regression tests to the testing guide.

## 2026-11-13

- Updated dashboard and matching service documentation and diagrams.
- Added links and an introduction to the documentation home page.
- Added Mermaid syntax validation to the documentation checks.

## 2026-11-11

- Added the decision log and PWA guide to MkDocs.

## 2026-11-10

- Documented manual academic records and CSV imports.
- Updated LMS guides for lecturer assignments and tutor-application reviews.

## 2026-11-09

- Documented learning preferences and tutor applications.
- Added the LMS adapter and mapping guide.

## 2026-11-04

- Added the MkDocs configuration.

## 2026-11-02 to 2026-11-03

- Added API, college registration and email verification guides.
- Documented LMS setup, scheduled imports and academic storage.
- Created the matching system, messaging and notification documentation.

## 2026-10-21 to 2026-10-22

- Created the documentation folders and users-service notes.
