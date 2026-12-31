# Decision log

These entries record implemented decisions. Reasons and alternatives were written up afterwards.

## 001 - Registration and email verification

**Date:** 2026-11-02

**Decision:** Keep signup in the registration service and login in the users service. Students select a college and verify an email matching its student domain.

**Why:** This checks access to the college email address before allowing sign-in.

**Other options:** Combine signup and login in one service, or use college single sign-on.

**Trade-off:** Registration depends on email delivery. College single sign-on would require a connection to each institution.

## 002 - Run Moodle imports in the background

**Date:** 2026-11-02

**Decision:** Use a separate LMS service, worker and database. Import on a schedule, encrypt saved API keys and keep the last successful import after a failure.

**Why:** Dashboard requests can use saved data when Moodle is slow or unavailable.

**Other options:** Fetch Moodle data on each page request, or run imports inside the web service.

**Trade-off:** Data can be out of date between syncs. The worker, database and encryption key need maintaining.

## 003 - Check permissions before rendering settings

**Date:** 2026-11-03

**Decision:** Check the session, role and college on the server before rendering college settings. Check permissions again at the API.

**Why:** Hiding a form with CSS or JavaScript leaves its contents in the page source.

**Other options:** Render all settings and rely on API checks, or put permission checks in the gateway.

**Trade-off:** Rendering depends on a successful session check. Gateway checks would also need college ownership information.

## 004 - Move account pages into the dashboard service

**Date:** 2026-11-09

**Decision:** Move account and preference pages to the dashboard service. Keep sign-in in the users frontend.

**Why:** Account pages share navigation and user flows with the dashboard.

**Other options:** Keep account pages in the users frontend, or combine all frontend pages in one service.

**Trade-off:** Gateway routes need updating, and the frontends need shared styles and scripts.

## 005 - Use scores for learning and teaching preferences

**Date:** 2026-11-09

**Decision:** Store visual, auditory, reading/writing and kinesthetic ratings from 0 to 10. Collect them during setup and allow edits from the account page.

**Why:** Scores give users a consistent way to express a mixture of preferences.

**Other options:** Use free text, or ask users to choose one category.

**Trade-off:** The server must validate every score. These ratings describe self-reported preferences.

## 006 - Check tutor eligibility for each module

**Date:** 2026-11-09; updated 2026-11-10

**Decision:** Let students apply for earlier-year modules in their programme. Lecturers review imported modules; college admins review manually managed modules. Approval grants module tutor membership.

**Why:** Tutor access needs a module-specific eligibility check and review.

**Other options:** Allow self-selection, or send all applications to college admins.

**Trade-off:** Missing year or lecturer information can block applications. Eligibility and reviewer permissions need checking again on approval.

## 007 - Keep Moodle mapping separate from tutoring rules

**Date:** 2026-11-09

**Decision:** Use provider and mapper interfaces to produce common academic records. Make Moodle hierarchy and role settings configurable.

**Why:** Colleges organise Moodle differently. Tutoring rules can use programme and year fields supplied by the mapper.

**Other options:** Assume one Moodle layout, or add LMS-specific checks throughout the application.

**Trade-off:** Each adapter needs mapping tests and must supply the fields used by eligibility checks.

## 008 - Allow colleges to enter academic records manually

**Date:** 2026-11-10

**Decision:** Add admin forms for courses, modules and enrolments. Store manual records separately from imports and use both sources for dashboards and tutor lookup.

**Why:** Colleges can manage records without an LMS connection, and manual entries survive later syncs.

**Other options:** Require an LMS connection, or allow direct edits to imported snapshots.

**Trade-off:** Both sources need college ownership checks and consistent relationships. Manual enrolment uses registered accounts.

## 009 - Preview CSV files before importing

**Date:** 2026-11-10

**Decision:** Provide module and user templates, preview files before import and validate again on apply. Save unregistered people as directory entries with pending assignments.

**Why:** Admins can check bulk records before saving them. Users still register and verify their own accounts.

**Other options:** Use forms for every record, or import valid rows immediately and report errors afterwards.

**Trade-off:** The importer needs file limits, line errors and duplicate handling. Interrupted writes may require a preview and retry.

## 010 - Use the same theme across pages

**Date:** 2026-11-10

**Decision:** Use shared navigation and neutral/lilac styles across dashboards, profiles and messaging.

**Why:** Shared styles keep navigation and controls consistent between pages.

**Other options:** Style each page separately, or keep the default Bootstrap appearance.

**Trade-off:** Shared CSS changes need checking across roles and screens.

## 011 - Use sliders for preference scores

**Date:** 2026-11-12

**Decision:** Use sliders instead of numeric input boxes to collect learning and teaching preference scores from 0 to 10.

**Why:** Sliders make the available score range visible while users adjust their preferences.

**Other options:** Keep numeric input boxes.

**Trade-off:** Sliders still need a visible value and server-side validation of submitted scores.

## 012 - Integrate tutor matching through the dashboard

**Date:** 2026-11-13

**Decision:** Build vectors in the dashboard using sorted preference keys, defaulting missing values to 0. Send them to the matching system using a POST request, then look up scores by tutor ID and sort tutors by similarity.

**Why:** The matching service stays independent. Sorted keys align vector dimensions, and an ID lookup avoids a nested search.

**Other options:** Send preference dictionaries to the matcher, or merge scores using a nested loop.

**Trade-off:** New keys can shift vector positions, so vectors must be rebuilt together for each request. Tutors without a score need explicit handling.

## 013 - Resolve conversation usernames through the users service

**Date:** 2026-11-13

**Decision:** Resolve conversation participant usernames through the users service when displaying messages rather than user ids. Keep participant IDs in the messaging database.

**Why:** IDs remain stable while displayed usernames come from the authoritative source.

**Other options:** Store username snapshots in messaging, or add a batch lookup endpoint.

**Trade-off:** Each distinct participant requires a lookup per page request, adding latency and a dependency on the users service. Inaccessible profiles show "Unavailable user"; other lookup failures prevent the page from loading.

## 014 - Encrypt messages in the database

**Date:** 2026-11-16

**Decision:** Encrypt message content before storing it in the database and decrypt it when retrieving.

**Why:** Protects sensitive message content from unauthorized access at the database level.

**Other options:** Store messages in plaintext and rely on database access controls, or use field-level encryption provided by the database.

**Trade-off:** Adds encryption and decryption overhead and requires secure key management.

## 015 - Store chat file attachments in GridFS

**Date:** 2026-11-20

**Decision:** Store uploaded files in MongoDB GridFS, encrypted with AES-256-GCM using the same key as message text, and send them as file messages in the chat. Allow PDF, DOCX and XLSX files up to 10 MB. Serve downloads through the messaging service, only to chat members. Nginx allows 11 MB on the upload route only.

**Why:** Files stay in the existing database (which simplified implementation), they are encrypted, and go through the same chat membership checks as messages. This gives a unified approach to message and file storage. GridFS handles files larger than a single document.

**Other options:** Store files on disk or in cloud storage like S3 or Azure Blob Storage or link to external file hosts.

**Trade-off:** Increased CPU cost from encrypting and decrypting files. Browsers and clients rely on the uploaded MIME type, which is checked only against the allowlist. Files cannot be recovered without the `MESSAGING_KEY` used for encryption.

## 016 - Add a separate sessions service

**Date:** 2026-11-24

**Decision:** Add `sessions_svc` with its own database to store tutoring sessions. A session starts as `booked` and can change once, to `completed` or `cancelled`. After each change the service sends a signed event to the reviews and payments services. If a service URL is not set, or sending fails, the event is logged and the session change still succeeds.

**Why:** Reviews and payments both depend on knowing when a session is booked, completed or cancelled. One service owning sessions keeps that logic in one place, and the booking and calendar work in YGPT-34 can build on it.

**Other options:** Store sessions in the users or messaging service, or have reviews and payments ask the sessions service for changes on a schedule.

**Trade-off:** Another service and database to run. Events are not retried yet, so a missed event needs fixing by hand.

## 017 - Separate platform admin role

**Date:** 2026-11-29

**Decision:** Add a `platform_admin` role alongside `college_admin`. It cannot be chosen at signup. The first platform admin is created by `scripts/make_platform_admin.py`; after that, platform admins create others from the platform dashboard. The role does not include college admin access.

**Why:** Moderation needs someone above college admins to handle escalated reports and platform bans. Keeping the roles separate means existing college ownership checks stay unchanged, and only an existing platform admin or someone with database access can create one.

**Other options:** Set platform admins from an environment variable, let anyone with a signup link become one, or let platform admins pass every college admin check.

**Trade-off:** Creating the first platform admin needs database access. A platform admin can create others but cannot remove them yet; use the script with `--remove`.

## 018 - Add a separate moderation service

**Date:** 2026-11-29

**Decision:** Add `moderation_svc` with its own database, `moderation_db`, to store message reports and admin tickets. It starts as a scaffold with only a health check; reports and tickets are added in YGPT-98, YGPT-102 and YGPT-78.

**Why:** Reports come from messaging now and from reviews later, and both college and platform admins work on the tickets. One service owning reports and tickets keeps that logic out of messaging and the users service.

**Other options:** Store reports in the messaging database, or keep tickets in the users or college service.

**Trade-off:** Another service and database to run. Reports need a copy of the reported message, because messaging stores messages encrypted (YGPT-101).

## 019 - Keep an encrypted copy of reported messages

**Date:** 2026-11-29

**Decision:** When a message is reported, messaging sends a decrypted copy of its text, file name and sent time with the report. The moderation service encrypts the copy with its own `MODERATION_KEY` (AES-256-GCM, as messaging uses) before saving it, and leaves it out of the filing response.

**Why:** Moderators need to see what was reported even if the message is deleted later. A separate key means moderation never holds `MESSAGING_KEY`, and only reported messages are copied out of messaging.

**Other options:** Store only the message ID and have moderation ask messaging for the text, give moderation `MESSAGING_KEY`, or store the copy in plain text.

**Trade-off:** Another key to manage and back up. The file itself is not copied, only its name.

## 020 - One ticket per reported message, handled by college then platform admins

**Date:** 2026-11-29

**Decision:** Reports about the same message or review join one active ticket. Tickets go to the reported college's admins; tickets with no college, and tickets a college admin escalates, go to platform admins. Resolving a ticket can suspend the reported user through a new users endpoint, which checks the admin may suspend that account.

**Why:** Several reports about one message should be handled once, with every reason visible. College admins know their users, so they handle tickets first, with platform admins as the next step. Asking the users service to suspend, with the admin's own session, keeps account rules in the service that owns accounts.

**Other options:** One ticket per report, let platform admins act on every ticket, or let moderation change account status directly.

**Trade-off:** Platform admins do not see a college's tickets until they are escalated. Suspension can only be undone in the database for now. Reports filed before tickets existed have no ticket.

## 021 - Change User Preference Object Shape

**Date:** 2026-11-30

**Decision:** The user preference object will have a consistent shape for both learning and teaching preferences, with `styles`, `availability`, and `location` as top-level keys under each preference type.

**Why:** This ensures a uniform structure for handling preferences in the frontend and backend, simplifying the logic for displaying and updating preferences.

**Other options:** Keep the existing shape with potentially different keys for learning and teaching preferences.

**Trade-off:** Requires migration of existing preference data to the new shape.

## 022 - Help tickets share the report workflow but are stored separately

**Date:** 2026-12-07

**Decision:** Students raise help tickets with their college admins, and college admins raise them with platform admins. Admins work on them in the same list as reports, with the same statuses, notes and escalation, plus replies to the requester. They are stored in their own `help_tickets` collection in `moderation_svc`.

**Why:** Admins should have one list and one way of working. A report ticket is about a reported user and is only read by admins, while a help ticket has no reported user and its requester reads the replies. Separate records and routes keep report evidence away from requesters.

**Other options:** Store both as one ticket type, use messaging chats, or add another service.

**Trade-off:** Two sets of similar routes, and the dashboard joins two lists. Nobody is notified of new tickets or replies yet.

## 023 - Platform admins can read every ticket

**Date:** 2026-12-07

**Decision:** College and platform admins get a **Tickets** page in place of the dashboard sections. Platform admins see every college's tickets there, but can only change ones raised or escalated to them. This replaces the part of decision 020 that hid a college's tickets until they were escalated.

**Why:** Platform admins need to see what is happening across colleges. Keeping a college's tickets read-only means each ticket still has one set of admins responsible for it.

**Other options:** Keep tickets hidden until escalated, or let platform admins act on every ticket.

**Trade-off:** Platform admins can read reported messages, help requests and notes from every college. The list is not split into pages yet.

## 024 - Warnings and mutes are stored in the moderation service

**Date:** 2026-12-07

**Decision:** Resolving a ticket can warn, mute or suspend the reported user. Warnings and mutes are stored in `moderation_svc`, and messaging checks for a mute or suspension before each message. Mutes last 1, 7 or 30 days, and college or platform admins can end them early. If moderation cannot be reached, messages are still sent.

**Why:** They come from tickets, so they belong with them, and a mute applies straight away even if the person already has a chat open. Ending by date means nobody has to remember to lift one.

**Other options:** Store them on the user account, or copy mutes into messaging.

**Trade-off:** Each message makes a request to moderation, and a muted user could send messages while it is down. A college admin can also end a mute that platform admins set on an escalated ticket.

## 025 - Bans and tutor removal are platform admin actions

**Date:** 2026-12-07

**Decision:** Platform admins can ban an account or remove its tutor status from a ticket. College or platform admins can lift a suspension, but only platform admins can lift a ban or restore tutor status. Banned accounts are kept. Removed tutors are marked with `tutor_removed` on the account.

**Why:** A suspension already blocks the whole platform, so a ban differs in who can lift it. Keeping the account stops its email address being used again. Tutor roles are granted from module approvals, so without a marker the role would return on the next sign-in.

**Other options:** Delete banned accounts, or remove every module approval.

**Trade-off:** A banned person can still sign up with a different email address. Loading a module's tutors makes one more request to the users service.

## 026 - Cancel sessions after a ban or tutor removal, but not a suspension

**Date:** 2026-12-07

**Decision:** Suspended, banned and removed tutors cannot be booked. A ban cancels all the person's upcoming sessions and removing tutor status cancels the ones they teach. A suspension keeps them. The other person is told the session is cancelled, but not why. Booking is refused if the users API cannot be reached.

**Why:** A suspension can be lifted before the session. The reason for an action is private to the person it is about. Checking in the sessions service covers the real booking flow when it is built.

**Other options:** Check accounts in the dashboard, or leave the other person to cancel.

**Trade-off:** Booking depends on the users API. A session booked at the same moment as a ban could be missed, and a session with a suspended person stays booked unless the other person cancels it.

## 027 - Use a provider interface for payments

**Date:** 2026-12-18

**Decision:** Payments go through a `PaymentProvider` interface in `payments_svc`, with Stripe as the first provider. `PAYMENT_PROVIDER` chooses which one is used. Provider event names are changed to our own before the rest of the service sees them.

**Why:** Only one file depends on Stripe, so the provider can be changed without rewriting the service. Tests can use a stand-in provider without contacting Stripe.

**Other options:** Call Stripe directly from the routes.

**Trade-off:** There is one more layer to follow. Changing provider would still mean tutors setting up payouts again, and payments in progress finishing with the old provider.

## 028 - Add a `budget` preference

**Date:** 2026-12-22

**Decision:** Add a `budget` preference to the user preference object, with options for €10, €15, and €20. This preference will be collected during setup and can be edited from the account page.

**Why:** This allows students to specify their budget for tutoring sessions, which can help tutors understand the financial constraints of their students and tailor their offerings accordingly.

**Other options:** Keep the existing preference structure without a budget option, or allow free-text input for budget preferences.

**Trade-off:** The server must validate the budget input, and the frontend needs to provide a user-friendly interface for selecting the budget.

## 029 - Book a session when the student pays, and hold the money

**Date:** 2026-12-18

**Decision:** A student requests a session and the tutor accepts by setting the price. The session is created only once the student has paid. The platform holds the money, and keeps 15% when the tutor is paid. Cancellations are refunded in full, except that a tutor can dispute the refund if the student cancels less than 24 hours before the start. If the tutor does not answer within 24 hours, the student is refunded.

**Why:** Unpaid bookings would block a tutor's time. Holding the money means a student can be refunded without asking the tutor to pay it back. How the 15% is worked out is in 030.

**Other options:** Book first and cancel if it is not paid for, or pay the tutor straight away.

**Trade-off:** The platform loses Stripe's card fee on each refund. Booking happens a few seconds after payment, and needs two background workers. Disputed refunds wait until admins can resolve them (YGPT-93).

## 030 - Pay tutors monthly, and take Stripe's charges off before the split

**Date:** 2026-12-18

**Decision:** Tutors are paid automatically on the 15th of each month. Stripe's charges come off first, then the platform keeps 15% of what is left. Stripe's monthly account fee is taken once a month for each tutor. A tutor can take money out sooner, and pays that payout's fee from their own share.

**Why:** Stripe charges for each tutor paid in a month and for each payout, so paying monthly costs less than paying after every session. With 15% of the full price, a tutor with one €25 session a month could cost the platform more than it earned. Taking the charges off first means the platform does not lose money on a payout.

**Other options:** Pay after every session, take 15% of the full price, or charge the payout fee to the platform every time.

**Trade-off:** Tutors can wait up to a month, and the account fee is a large part of one small payout. The account and payout fees are written in the code, so they must be updated if Stripe changes its prices.

## 031 - Session disputes are help tickets that hold the payment

**Date:** 2026-12-27

**Decision:** A student can report a problem with a session during its 24-hour dispute period. The tutor can accept it, refunding the student, or reject it, passing it to the college's admins. If the tutor does not answer within 24 hours, the student is refunded. A tutor can also dispute a late cancellation's refund, which goes straight to admins. Each dispute is a help ticket that both people can read and reply to, and the payment is held until it is settled. Resolving it means choosing to refund the student in full, refund part of the price and pay the tutor the rest, or pay the tutor straight away. It cannot be dismissed.

**Why:** Many complaints can be settled between the two people, so admins only see the ones the tutor disagrees with. Admins already work on help tickets, with replies, notes and escalation. Holding the payment before the ticket opens means money cannot leave while a problem is being looked into. Once an admin has decided for the tutor, waiting out the rest of the dispute period would only delay their pay.

**Other options:** A separate disputes queue in the payments service, resuming the dispute period after a decision for the tutor, or only allowing full refunds.

**Trade-off:** Moderation and payments must both be running to open, answer or settle a dispute. Stripe keeps its card fee on a partial refund, so it comes out of what is split. Stripe chargebacks are left for later.

## 032 - Tips are paid like sessions, with no platform share

**Date:** 2026-12-27

**Decision:** A student can tip a tutor from €1 to €100 after a completed session that was not refunded or disputed. The tip is its own payment through Stripe's checkout, due to the tutor straight away, and added to their next payout. The platform takes no share, but the tip's card fee comes off it.

**Why:** Saving a tip like a session's payment reuses checkout, duplicate refunds, card fees and payouts. There is no dispute period because a tip is a gift for a session already finished. Taking the card fee off the tip means tips never cost the platform money.

**Other options:** Taking 15% of tips, the platform paying the card fee, sending each tip to the tutor straight away, or adding the tip to the session's own payment.

**Trade-off:** One tip per session. Small tips lose a large part to the card fee, so the minimum is €1. A tip is not refunded if the session is.

## 033 - Chargebacks hold the payment, and frequent refunds open a ticket

**Date:** 2026-12-27

**Decision:** A chargeback holds the payment until the bank decides. If the bank sides with the student after the tutor was paid, the tutor owes it back from their next payouts. The platform always pays Stripe's dispute fee. Every chargeback opens a ticket for the college's admins, flags the student and puts their account under review, so they cannot use it until an admin lets them back in or closes it. Closing an account cancels and refunds their upcoming sessions. A ticket is also opened when the same student and tutor have 2 refunds or chargebacks within 30 days, or one person has 3. Admins see both people's refund history on dispute and refund tickets.

**Why:** Refunds and chargebacks cost the platform Stripe's fees, and repeated ones between the same people can mean they pay each other outside the platform. Admins need the pattern in front of them to judge a dispute. Taking a lost chargeback from later payouts means the tutor is not paid twice for a session the student got back.

**Other options:** The platform covering lost chargebacks, the tutor paying the dispute fee, leaving the student's account open during a chargeback, blocking accounts for refund patterns as well, or higher limits.

**Trade-off:** Refund pattern alerts can flag honest people, so they only open a ticket for an admin to look into. A student under review keeps their upcoming sessions unless their account is closed. Completed sessions are still paid to their tutors. A tutor who stops tutoring keeps what they owe. What a tutor owes is an estimate of what they were paid for that session, as fees in a payout are shared.

## 034 - Sessions are held during an account review, and any session can be rescheduled

**Date:** 2026-12-27

**Decision:** While a student's account is under review after a chargeback, their upcoming sessions are held. A held session is not completed, so its tutor is not paid for it. 72 hours before it starts, the tutor is told not to attend, as it is pending rescheduling or cancellation. If the student is let back in, they choose for each one whether to go ahead at the planned time, reschedule or cancel. Cancelling refunds them in full, however late. If their account is closed, held sessions are also refunded in full. Completed sessions are still paid to their tutors. Either person can ask to reschedule any booked session, and the other accepts, declines or proposes another time.

**Why:** A tutor should not turn up for a student who cannot sign in, but cancelling straight away would undo sessions for a student an admin later clears. Holding the money means the tutor is not paid for a session that may never happen. The platform caused the disruption, so keeping a fee would be hard to justify under Irish and EU consumer law, which treats a trader keeping money for its own cancellation as a likely unfair term. Passing on the card fee could also count as a card surcharge.

**Other options:** Cancelling held sessions as soon as the review starts, keeping them booked as normal, keeping the card fee and a late platform fee as a cancellation fee, or letting only the tutor reschedule.

**Trade-off:** A held session whose time passes during the review never takes place, and the tutor is not paid unless the student reschedules. The platform pays the card fee on every session cancelled after a review. The tutor alert is on their sessions page, as there are no emails or pushed notifications yet.

## 035 - The platform keeps a cancellation fee after the 14-day cooling-off period

**Date:** 2026-12-27

**Decision:** A student who cancels within 14 days of paying is refunded in full, however close to the start. After that, the platform keeps a cancellation fee and the tutor is not paid. The fee is Stripe's fee for a non-EU card on the price (3.25% + €0.25), rounded to the nearest euro, plus €1 for hosting. Less than 24 hours before the start, the platform's 15% share is kept as well. The tutor can no longer dispute a late cancellation's refund. Students see the rules and amounts before they pay and before they cancel.

**Why:** EU and Irish consumer law give 14 days from booking to cancel a service bought online for a full refund, and no fee can be charged in that time. After that, a fee stated before booking that covers the platform's real costs is reasonable. A fixed fee, the same for every payment method, is not a card surcharge, which is banned, and the non-EU rate means it always covers Stripe's fee. The tutor loses nothing they had earned, so there is nothing for them to dispute, and admins no longer decide late cancellations.

**Other options:** The tutor keeping the payment for a late cancellation, which decision 029 allowed, charging the actual card fee, or a percentage fee.

**Trade-off:** Most sessions are booked less than 14 days ahead, so most cancellations are free and the platform pays the card fee on them. A tutor gets nothing when a student cancels at the last minute. Old payments and tickets can still be disputed refunds, so moderation and the session page still show them.

## 036 - Tutors can dispute late cancellations, and students are offered a reschedule first

**Date:** 2026-12-27

**Decision:** After the 14-day cooling-off period, a tutor has 24 hours to answer a late cancellation (less than 24 hours before). If they let it go, the platform keeps only the fixed fee. If they ask for part of the payment, an admin decides, and can give the tutor at most half the price. If they do neither, the usual late fee is kept. Before a student cancels, they are asked if they would rather reschedule for free. A tutor accepting a new time can change the price. The student accepts a lower price and is refunded the difference, or pays a higher one, or keeps the original time. If a reschedule asked for instead of cancelling does not happen, the refund is worked out from when the student first asked. Admins see each person's late cancellations.

**Why:** A tutor loses a slot at short notice, so they can ask to be paid for part of it, but a student with a good reason should not pay the platform's share once the tutor accepts it. Capping the tutor at half means the student always gets something back. Counting from the student's first request means a slow answer cannot cost them more. Under unfair terms law a trader cannot raise the price without letting the consumer back out, so refusing a higher price never costs the student more than cancelling when they asked. Counting late cancellations by tutors lets admins see a tutor who often cancels late, as that costs them nothing.

**Other options:** No tutor dispute, as in decision 035, the tutor keeping the whole payment, charging only the difference for a higher price, or rescheduling only at the same price.

**Trade-off:** For a higher price the student pays the new price in full and the first payment is refunded, so their card shows both for a few days and the platform loses Stripe's fee on the first payment. Charging only the difference would mean two payments per session in every refund, payout and chargeback. A partial payment to the tutor after a dispute replaces the fixed fee, and the platform takes its share from the tutor's part instead.

## 037 - Add notifications service

**Date:** 2026-12-28

**Decision:** Introduce a notifications service to handle all user notifications, including in-app and email notifications. The service will have its own API and will be integrated with other services as needed.

**Why:** Centralizing notifications allows for consistent handling, easier maintenance, and better user experience. It also decouples notification logic from other services.

**Other options:** Send notifications directly from each service.

**Trade-off:** Adds another service to maintain and deploy, but improves overall system architecture and user experience.

## 038 - Allow only the dashboard to access notification service

**Date:** 2026-12-28

**Decision:** Restrict access to the notifications service so that only the dashboard service can interact with it.

**Why:** This ensures that all notifications are funneled through a single point, maintaining consistency and security. It also prevents other services from bypassing the centralized notification logic.

**Other options:** Allow multiple services to access the notifications service directly.

**Trade-off:** Limits flexibility for other services to send notifications directly, but enhances control and security over notification handling.

## 039 - Reviews move a tutor a little in the list, without changing their match

**Date:** 2026-12-28

**Decision:** Tutors for a module are sorted by their match plus a small amount for their reviews: 10 points times how far their average is from 3 stars (as a share of the 2 stars either way), times count / (count + 5). A 3-star average moves nothing. One 5-star review moves a tutor under 2 points, and many move them up to 10. The match percentage students see is not changed. If reviews can't be loaded, tutors are sorted by match only.

**Why:** Students should see well-reviewed tutors first, but the match is how the platform fits a tutor to how the student learns, and a few reviews say little. Weighting by the number of reviews stops one early 5-star or 1-star review from moving a new tutor far. Keeping the shown match unchanged keeps it meaning the same thing on every card.

**Other options:** Sorting by rating, sorting by match only and showing ratings beside it, or a separate "top rated" sort.

**Trade-off:** A tutor 10 points behind on match can only pass another with many reviews and a much higher average. The numbers are a starting point to tune once there are real reviews.

## 040 - Automatic tickets after 3 low reviews in 30 days

**Date:** 2026-12-28

**Decision:** When someone gets 3 or more reviews of 1 or 2 stars in 30 days, or writes 3 or more, reviews_svc raises a moderation ticket about them for their college's admins. Each kind is raised at most once per person in 30 days, and hidden reviews don't count. Both numbers are settings.

**Why:** One bad review can be a bad day, but a pattern is something an admin should look at: a tutor who keeps leaving students unhappy, or someone using reviews to hit back. Counting the people who write many low reviews protects tutors and students from unfair reviews as well as finding poor tutoring. Sending them to admins as tickets reuses the warn, mute and remove actions they already have, and a person decides what to do.

**Other options:** Hiding or lowering low reviews automatically, a share of low reviews instead of a count, or only flagging tutors.

**Trade-off:** A busy tutor gets more reviews, so reaches 3 low ones sooner than a quiet tutor with the same share. The ticket shows the reviews so admins can judge, and the numbers can be tuned once there are real reviews.

## 041 - Payments and reviews send notifications through the dashboard

**Date:** 2026-12-29

**Decision:** payments_svc and reviews_svc send notifications to a signed dashboard route, which checks each one and passes it on to notification_svc, keeping entry 038. Each service saves a notification with a key before sending it, and sends it again if the dashboard or notification_svc is down. The dashboard adds the key to the payload and, on a retry, sends nothing if the person already has a notification with that key.

**Why:** Entry 038 keeps notification_svc behind one caller. The dashboard limits the other services to their own six types, roles and values, so they can't send messages or ticket notifications. Saving first means a notification about money isn't lost when a service is down, and checking the key stops a duplicate when the first try was saved but its email failed.

**Other options:** Calling notification_svc directly with the dashboard secret, which entry 038 rules out, or a key that notification_svc itself checks, which needs a change to it.

**Trade-off:** Another hop and another secret. The dashboard looks only at the person's 20 newest notifications, so a retry after many others arrive could still send twice, and when it finds the key it doesn't send the failed email again.

## 042 - Store and authorize student tutoring requests separately

**Date:** 2026-12-29

**Decision:** Store student tutoring requests in a separate service and MongoDB
database. The dashboard signs verified user and college context, and only signs
tutor module scopes after an LMS membership check. The service restricts reads
by college and owner or tutor scope, and updates by student ownership.

**Why:** A student's request for help in a module is distinct from a direct
session proposal or booked session. The service should enforce its own access
rules instead of relying only on dashboard route checks.

**Other options:** Store these requests in sessions, verify the user session
again in the request service, or publish a request-created event.

**Trade-off:** The service trusts the dashboard's signed identity and module
claims, and authentication requires MongoDB to record nonces. Tutor reads
depend on LMS availability. Notifications are best-effort; publishing events
and completing proposal workflows remain future work.

## 043 - Student requests shared secret for dashboard verification

**Date:** 2026-12-29

**Decision:** The student_request_svc uses a shared secret to verify requests coming from the dashboard. The dashboard signs requests with this secret, and the service checks it before processing any student tutoring request.

**Why:** Ensures that only the dashboard can create or modify student tutoring requests, maintaining the integrity and security of the service.

**Other options:** Relying solely on signed JWTs from the dashboard, or using a more complex OAuth flow.

**Trade-off:** Adds a shared secret to manage and rotate, but simplifies verification and keeps the service secure without complex authentication flows.

## 044 - Handle proposal transition errors in student request service

**Date:** 2026-12-29

**Decision:** The student_request_svc will handle errors that occur during proposal transitions by logging the error, notifying the relevant parties, and ensuring the system remains in a consistent state. The service will not automatically retry failed transitions but will provide mechanisms for manual intervention and retry.

**Why:** Proposal transitions are critical to maintaining the integrity of tutoring requests and sessions. Handling errors explicitly ensures that failures are visible and can be addressed without corrupting the state of the system.

**Other options:** Automatically retrying failed transitions, or rolling back related changes in other services.

**Trade-off:** Adds complexity to error handling and requires monitoring and manual intervention, but prevents silent failures and maintains system consistency.
