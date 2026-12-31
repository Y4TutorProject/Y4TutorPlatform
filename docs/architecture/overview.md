# Architecture overview

The prototype uses Flask services behind an Nginx gateway. The browser opens one origin, and Nginx sends each page or API request to the service that handles it. Frontend templates share CSS and JavaScript from `frontend_shared.`

This diagram follows `docker-compose.yml` and `nginx/default.conf`. It shows the current connections, not planned services.

```mermaid
flowchart LR
    browser[Browser or installed PWA] --> gateway[Nginx gateway]
    gateway --> login[Users frontend]
    gateway --> signup[Registration frontend]
    gateway --> dashboard[Dashboard service]
    gateway --> users[Users API]
    gateway --> registration[Registration API]
    gateway --> college[College API]
    gateway --> lms[LMS API]
    gateway -->|Socket.IO and chat API| messaging[Messaging service]
    gateway --> sessions[Sessions API]
    gateway --> moderation[Moderation API]
    gateway -->|Webhooks| payments[Payments service]
    dashboard -->|Session checks through gateway| gateway
    dashboard -->|Signed chat requests| messaging
    dashboard -->|Signed tutoring requests| studentrequests[Student request service]
    studentrequests --> studentrequestsdb[(Student requests database)]
    users -->|Internal module tutor role lookup| lms
    users --> usersdb[(Users database)]
    registration --> usersdb
    registration --> mail[Mailpit: local email]
    college --> collegedb[(College database)]
    college -->|Session and CSRF checks| gateway
    lms --> lmsdb[(LMS database)]
    worker[LMS worker] --> lmsdb
    lms -->|Internal academic API| college
    worker -->|Internal academic API| college
    lms -->|Read-only HTTPS| moodle[Moodle]
    worker -->|Read-only HTTPS| moodle
    messaging --> chatdb[(Messaging database)]
    sessions --> sessionsdb[(Sessions database)]
    sessions -->|Signed session events| payments
    payments -->|Book paid sessions| sessions
    dashboard -->|Signed payment requests| payments
    payments -->|Checkout, refunds and payouts| stripe[Stripe]
    payments --> paymentsdb[(Payments database)]
    sessions -->|Signed session events| reviews[Reviews service]
    reviews --> reviewsdb[(Reviews database)]
    dashboard -->|Signed review requests| reviews
    moderation --> moderationdb[(Moderation database)]
    messaging -->|Signed reports| moderation
    moderation -->|Admin session checks| gateway
    moderation -->|Signed cancellations| sessions
    sessions -->|Account checks| users
```

The diagram omits individual route prefixes for readability. See the API overview and the gateway configuration for these routes.

## Service responsibilities

| Service | Responsibility | Storage or Dependency |
| --- | --- | --- |
| Users frontend | Sign-in page | Users API |
| Registration frontend | Signup, email verification and college registration pages | Registration and college APIs |
| Dashboard | Signed-in pages, account forms, tutor lookup and messaging hand-off | Users, college, LMS and messaging APIs |
| Users API | Login, sessions, usernames, preference scores and tutor account-role reconciliation | Users database and LMS API |
| Registration API | Signup and email verification | Users database and Mailpit |
| College API | College ownership, courses, modules and manual assignments | College database |
| LMS API and worker | Connections, imports, scheduled syncs and module participation | LMS database, college API and Moodle |
| Messaging | Stored chats, messages, read state, message reports and [Socket.IO](http://Socket.IO) delivery | Messaging database and moderation API |
| Matching | Standalone preference-vector ranking endpoint | Supplied vectors |
| Student requests | Student tutoring requests and proposal counts; proposal workflows are not yet implemented | Student requests database |
| Sessions and worker | Session requests, booked sessions and signed session events for reviews and payments | Sessions database |
| Payments and worker | Checkout, held payments, refunds, tutor payouts and provider webhooks | Payments database and Stripe |
| Reviews | Reviews after completed sessions, who can review and until when, and ratings | Reviews database |
| Moderation | Reports about messages and reviews, and admin tickets | Moderation database |

## Registration flow

```mermaid
sequenceDiagram
    actor Student
    participant Browser
    participant Gateway
    participant Registration
    participant Mailpit
    participant Users
    Student->>Browser: Submit signup form
    Browser->>Gateway: Get registration CSRF token
    Gateway->>Registration: Request token
    Registration-->>Browser: Token and registration cookie, through gateway
    Browser->>Gateway: Submit signup with token and cookie
    Gateway->>Registration: Validate and create pending account
    Registration->>Mailpit: Send verification email
    Student->>Browser: Open verification link
    Browser->>Gateway: Submit verification token
    Gateway->>Registration: Verify email
    Student->>Browser: Sign in
    Browser->>Gateway: Login with users-service CSRF token
    Gateway->>Users: Validate credentials and verified email
    Users-->>Browser: Users session, through gateway
```

## Permissions and data ownership

The users API is the source of the signed-in account's identity. College and LMS routes check the session and CSRF token through that service. College ownership and module membership checks happen in the service that owns the records.

The college service owns academic courses and modules. The LMS service stores imported profiles and references to academic catalogues, plus module memberships and tutor applications. It accesses college records through an authenticated internal API rather than reading the college database directly.

The dashboard signs backend requests to messaging with `DASHBOARD_SHARED_SECRET`. Messaging uses its own session cookie and checks that a user belongs to the chat.

The sessions and reviews services also require dashboard requests signed with `DASHBOARD_SHARED_SECRET`. `student_request_svc` signs session creation requests to `sessions_svc` with a separate `STUDENT_REQUESTS_SHARED_SECRET`; sessions signs the events it sends to reviews and payments with `EVENTS_SHARED_SECRET`.

Services that file reports with the moderation service sign them with `MODERATION_SHARED_SECRET`. Moderation uses the same secret to ask the sessions service to cancel sessions.

The payments and reviews services send their notifications to the dashboard, signed with `NOTIFICATIONS_SHARED_SECRET`. Only the dashboard calls the notification service (decision log entries 038 and 041).
