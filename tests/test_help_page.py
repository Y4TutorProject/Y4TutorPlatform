import html as escaping
import json

import pytest

from test_platform_dashboard import PLATFORM_ADMIN, STUDENT, frontend, upstream  # noqa: F401

COLLEGE_STUDENT = {**STUDENT, "college_id": "c1", "username_completed": True}
COLLEGE_ADMIN = {**COLLEGE_STUDENT, "id": "a1", "roles": ["college_admin"]}


def page(frontend, path="/help"):
    response = frontend.get(path)
    assert response.status_code == 200
    return response.get_data(as_text=True)


@pytest.mark.parametrize("user, helpers", [(COLLEGE_STUDENT, "your college admins"), (COLLEGE_ADMIN, "platform admins")])
def test_page_says_who_the_ticket_goes_to(frontend, upstream, user, helpers):
    upstream.user = user
    html = page(frontend)
    assert f"Raise a ticket with {helpers}" in html
    assert 'id="help-form"' in html
    assert 'href="/help" aria-current="page"' in html
    assert ("are in <a href=\"/tickets\"" in html) is (user is COLLEGE_ADMIN)


def test_student_without_a_college_is_told_why(frontend, upstream):
    upstream.user = {**COLLEGE_STUDENT, "college_id": None}
    html = page(frontend)
    assert "needs to belong to a college" in html
    assert 'id="help-form"' not in html


def test_platform_admins_are_sent_to_tickets(frontend):
    assert frontend.get("/help").headers["Location"].endswith("/tickets")
    assert 'href="/help"' not in page(frontend, "/tickets")


@pytest.mark.parametrize("user, scope", [(COLLEGE_ADMIN, "college"), (PLATFORM_ADMIN, "platform")])
def test_admins_have_a_tickets_tab(frontend, upstream, user, scope):
    upstream.user = user
    html = page(frontend, "/tickets")
    assert f'id="tickets" data-scope="{scope}"' in html
    assert "tickets.js" in html and 'id="muted-list"' in html
    assert 'href="/tickets" aria-current="page"' in html
    assert ("Raise a ticket with platform admins" in html) is (scope == "college")
    assert 'href="/tickets"' in page(frontend, "/tutor-applications")


@pytest.mark.parametrize("user", [COLLEGE_STUDENT, {**COLLEGE_ADMIN, "college_id": None}])
def test_other_accounts_have_no_tickets_tab(frontend, upstream, user):
    upstream.user = user
    assert frontend.get("/tickets").status_code == 403
    assert 'href="/tickets"' not in page(frontend, "/tutor-applications")


def test_platform_admins_get_college_names(frontend, upstream):
    upstream.replies["/platform/colleges"] = {"colleges": [{"id": "c1", "name": 'St "A" & B\'s'}]}
    html = page(frontend, "/tickets")
    start = html.index('data-college-names="') + len('data-college-names="')
    assert json.loads(escaping.unescape(html[start:html.index('"', start)])) == {"c1": 'St "A" & B\'s'}


def test_tickets_page_when_the_college_service_fails(frontend, upstream):
    upstream.replies["/platform/colleges"] = 503
    assert 'id="tickets"' in page(frontend, "/tickets")
    upstream.replies["/platform/colleges"] = 401
    assert frontend.get("/tickets").headers["Location"].endswith("/login")
