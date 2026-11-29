import json
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from dashboard_svc.app import create_app

PLATFORM_ADMIN = {"id": "admin-1", "username": "platform", "roles": ["platform_admin"],
                  "email_verified": True, "username_completed": True}
STUDENT = {"id": "student-1", "username": "student", "roles": ["student"], "email_verified": True}

SUMMARY = {"total": 5, "by_role": {"student": 3, "tutor": 1, "college_admin": 1, "platform_admin": 1},
           "by_status": {"active": 4, "suspended": 1},
           "colleges": {"c1": {"total": 4, "students": 3, "tutors": 1, "admins": 1}}}
COLLEGES = [{"id": "c1", "name": "North College", "domain": "north.test", "status": "active", "admin_id": "a"},
            {"id": "c2", "name": "South College", "domain": None, "status": "suspended", "admin_id": None}]
ADMINS = [{"id": "admin-1", "username": "platform", "email": "platform@example.test", "status": "active"}]


class Upstream:
    """Answers the dashboard's upstream requests by URL, recording each one."""

    def __init__(self, user):
        self.user = user
        self.replies = {
            "/platform/summary": {"summary": SUMMARY},
            "/platform/admins": {"admins": ADMINS},
            "/platform/colleges": {"colleges": COLLEGES},
            "/tickets/summary": {"colleges": {"c1": {"open": 3, "escalated": 1}}, "noCollege": 2},
        }
        self.down = set()

    def open(self, request, timeout):
        url = request.full_url
        if any(url.startswith(base) for base in self.down):
            raise URLError("down")
        if url.endswith("/users/me"):
            return BytesIO(json.dumps({"user": self.user}).encode())
        if url.endswith("/health"):
            return BytesIO(b"{}")
        for path, reply in self.replies.items():
            if url.endswith(path):
                if isinstance(reply, int):
                    raise HTTPError(url, reply, "error", {}, BytesIO(b"{}"))
                return BytesIO(json.dumps(reply).encode())
        raise HTTPError(url, 404, "not found", {}, BytesIO(b"{}"))


@pytest.fixture
def upstream():
    return Upstream(PLATFORM_ADMIN)


@pytest.fixture
def frontend(upstream):
    app = create_app({
        "TESTING": True, "SECRET_KEY": "test-key", "WTF_CSRF_ENABLED": False,
        "USERS_API_URL": "http://users.test", "COLLEGE_API_URL": "http://college.test",
        "LMS_API_URL": "http://lms.test", "MESSAGING_API_URL": "http://messaging.test",
        "MATCHING_API_URL": "http://matching.test", "SESSIONS_API_URL": "http://sessions.test",
        "MODERATION_API_URL": "http://moderation.test",
    })
    app.extensions["users_opener"] = upstream
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")
    return client


def page(frontend):
    response = frontend.get("/platform-dashboard")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_platform_dashboard_shows_system_overview(frontend):
    html = page(frontend)
    assert "Platform Dashboard" in html
    assert "<dt>Accounts</dt><dd>5</dd>" in html
    assert "<dt>Suspended accounts</dt><dd>1</dd>" in html
    assert "<dt>Colleges</dt><dd>2</dd>" in html
    assert "<dt>Active colleges</dt><dd>1</dd>" in html
    assert html.count("Reachable</span>") == 7
    assert "<dt>Tickets with no college</dt><dd>2</dd>" in html


def test_platform_dashboard_has_a_card_per_college_with_status_counts_and_tickets(frontend):
    html = page(frontend)
    assert 'data-college-id="c1"' in html and 'data-college-id="c2"' in html
    assert "status-active" in html and "status-suspended" in html
    assert "<dt>Students</dt><dd>3</dd>" in html
    assert "No email domain" in html
    assert "3 open · 1 escalated to platform admins" in html
    assert "0 open" in html  # South College has no tickets


def test_platform_dashboard_lists_admins_and_create_form(frontend):
    html = page(frontend)
    assert "platform@example.test" in html
    assert 'id="create-platform-admin-form"' in html
    assert "platform_admin.js" in html


def test_platform_dashboard_shows_unreachable_services(frontend, upstream):
    upstream.down = {"http://college.test", "http://matching.test"}
    html = page(frontend)
    assert "Colleges are unavailable" in html
    assert html.count("Unreachable</span>") == 2
    assert "<dt>Accounts</dt><dd>5</dd>" in html


def test_platform_dashboard_handles_users_service_errors(frontend, upstream):
    upstream.replies["/platform/summary"] = 503
    upstream.replies["/platform/admins"] = 503
    html = page(frontend)
    assert "Account counts are unavailable" in html
    assert "platform admin list is unavailable" in html


def test_platform_dashboard_redirects_when_session_ends(frontend, upstream):
    upstream.replies["/platform/summary"] = 401
    response = frontend.get("/platform-dashboard")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_platform_dashboard_refuses_other_roles(frontend, upstream):
    upstream.user = STUDENT
    assert frontend.get("/platform-dashboard").status_code == 403


def test_platform_only_account_goes_to_platform_dashboard(frontend):
    response = frontend.get("/dashboard")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/platform-dashboard")


def test_platform_nav_link_only_for_platform_admins(frontend, upstream):
    assert 'href="/platform-dashboard"' in page(frontend)
    upstream.user = {**STUDENT, "username_completed": True}
    assert 'href="/platform-dashboard"' not in frontend.get("/account").get_data(as_text=True)


def test_platform_dashboard_has_the_tickets_section(frontend):
    html = page(frontend)
    assert 'id="tickets" data-scope="platform"' in html
    assert "tickets.js" in html


def test_ticket_counts_unavailable_when_moderation_is_down(frontend, upstream):
    upstream.down = {"http://moderation.test"}
    html = page(frontend)
    assert html.count("Ticket counts are unavailable.") == 2
    assert "<dt>Tickets with no college</dt><dd>–</dd>" in html
    assert "Colleges are unavailable" not in html


def test_college_admin_dashboard_has_the_tickets_section(frontend, upstream):
    upstream.user = {"id": "a1", "username": "admin", "roles": ["college_admin"], "college_id": "c1",
                     "email_verified": True, "username_completed": True}
    response = frontend.get("/admin-dashboard")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'id="tickets" data-scope="college"' in html
    assert "tickets.css" in html
