# API specs

[openapi.yaml](openapi.yaml) contains the OpenAPI 3.1 reference for registration, users, colleges, dashboard routes, messaging, notifications, student requests, sessions, payments, moderation, LMS connections and gateway health. Open it in Swagger Editor or import it into Postman. Notification and student-request service endpoints use the internal Docker Compose servers specified on those operations; they are not exposed through the public gateway.

Browser POST requests need a CSRF token from the receiving service and its matching session cookie. College and LMS requests use the users-service token and session. Internal notification requests use the dashboard signatures documented in the specification instead of browser CSRF. Local verification emails appear at <http://localhost:8025>.

## Reference coverage

| Area | Guide |
| --- | --- |
| Accounts, usernames and preferences | [Users and registration](../architecture/users.md) |
| Courses, modules, assignments and CSV imports | [Manual academic records](../architecture/manual-academics.md) |
| LMS connections, student modules and tutor applications | [LMS integration](../architecture/lms-integration.md) |
| Matching requests | [Matching system](../architecture/matching-system.md) |
| Chat sessions and Socket.IO | [Messaging](../architecture/messaging.md) |
| Notification records and API design | [Notifications](../architecture/notifications.md) |
| Student tutoring requests and authorization | [Student tutoring requests](../architecture/student-requests.md) |
| Tutoring sessions and session events | [Sessions](../architecture/sessions.md) |
| Session payment records and provider webhooks | [Payments](../architecture/payments.md) |
| Message reports and admin tickets | [Moderation](../architecture/moderation.md) |
