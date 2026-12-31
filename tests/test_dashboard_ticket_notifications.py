import json
import re
import sys
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import mongomock
import pytest
import requests

from dashboard_svc.app import create_app


def ticket(**overrides):
    base = {
        "id": "ticket-1",
        "requesterId": "student-1",
        "collegeId": "college-1",
        "level": "college",
        "escalatedAt": None,
        "canAct": True,
    }
    return {**base, **overrides}


@pytest.fixture
def dashboard(monkeypatch):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "dashboard-test-secret",
            "WTF_CSRF_ENABLED": False,
            "USERS_API_URL": "http://users.test",
            "MODERATION_API_URL": "http://moderation.test",
            "DASHBOARD_SHARED_SECRET": "dashboard-secret",
            "NOTIFICATIONS_API_URL": "http://notifications.test",
        }
    )
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")
    state = {"ticket": ticket(), "requester_roles": ["student"]}

    def opener(upstream, timeout):
        url = upstream.full_url
        if url.endswith("/users/me"):
            body = {"user": {
                "id": "admin-1",
                "username": "Admin",
                "email_verified": True,
                "roles": ["college_admin"],
                "college_id": "college-1",
                "status": "active",
            }}
        elif url.endswith("/users/student-1"):
            body = {"user": {"id": "student-1", "username": "Student", "roles": state["requester_roles"]}}
        elif "/help-tickets/" in url:
            body = state["ticket"]
        else:
            pytest.fail(f"Unexpected upstream request: {url}")
        return BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(app.extensions["users_opener"], "open", opener)
    return app, client, state


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "dashboard_svc.routes.help_tickets.send_ticket_update_notification",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    return calls


@pytest.mark.parametrize("items", [
    [],
    [{"title": "Ticket updated", "body": "Hello <student>"}],
])
def test_notification_center_renders_service_response(dashboard, monkeypatch, items):
    _, client, _ = dashboard

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"items": items}

    def get(url, timeout, headers, allow_redirects):
        assert url == "http://notifications.test/user_notifications/admin-1"
        assert timeout == 5
        assert headers["X-Dashboard-Signature"]
        assert allow_redirects is False
        return Response()

    monkeypatch.setattr("dashboard_svc.notification_handler.requests.get", get)
    response = client.get("/notification-center")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "<h1>Notifications</h1>" in html
    if items:
        assert "Hello &lt;student&gt;" in html
        assert "No notifications." not in html
    else:
        assert "No notifications." in html


def test_notification_center_displays_safe_links_as_cards(dashboard, monkeypatch):
    _, client, _ = dashboard
    items = [
        {"body": "Ticket updated: http://localhost:8080/help?a=1&b=2",
         "link": "http://localhost:8080/help?a=1&b=2"},
        {"body": "New message", "link": "/messages"},
        {"body": "No destination", "link": None},
        {"body": "Unsafe link", "link": "javascript:alert(1)"},
    ]

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"items": items}

    monkeypatch.setattr("dashboard_svc.notification_handler.requests.get", lambda *args, **kwargs: Response())
    response = client.get("/notification-center")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'href="/dashboard/static/notifications.css"' in html
    assert '<ul class="notifications-list">' in html
    assert '<a class="notification-card" href="http://localhost:8080/help?a=1&amp;b=2">Ticket updated</a>' in html
    assert '<a class="notification-card" href="/messages">New message</a>' in html
    assert '<div class="notification-card">No destination</div>' in html
    assert '<div class="notification-card">Unsafe link</div>' in html
    assert 'href="javascript:alert(1)"' not in html
    assert client.get("/dashboard/static/notifications.css").status_code == 200


def test_badge_and_mark_read_use_the_authenticated_user(dashboard, monkeypatch):
    _, client, _ = dashboard
    seen = []
    monkeypatch.setattr("dashboard_svc.notification_handler.get_unread_count", lambda user_id: seen.append(("count", user_id)) or 3)
    monkeypatch.setattr("dashboard_svc.notification_handler.mark_notifications_read", lambda user_id: seen.append(("read", user_id)) or 2)

    assert client.get("/notification-unread-count?recipient_id=other").json == {"count": 3}
    assert client.post("/notification-center/read", json={"recipient_id": "other"}).json == {"marked": 2}
    assert seen == [("count", "admin-1"), ("read", "admin-1")]


def test_badge_and_mark_read_report_upstream_failure(dashboard, monkeypatch):
    _, client, _ = dashboard

    def fail(_):
        raise requests.ConnectionError("unavailable")

    monkeypatch.setattr("dashboard_svc.notification_handler.get_unread_count", fail)
    monkeypatch.setattr("dashboard_svc.notification_handler.mark_notifications_read", fail)
    assert client.get("/notification-unread-count").status_code == 503
    assert client.post("/notification-center/read").status_code == 503


def test_notification_center_read_flow_with_real_notification_service(dashboard, monkeypatch):
    from notification_svc import create_app as create_notification_app
    from notification_svc.notifications_dao.mongo_notification_dao import MongoNotificationDAO

    dashboard_app, client, _ = dashboard
    dashboard_app.config["WTF_CSRF_ENABLED"] = True
    store = MongoNotificationDAO(collection=mongomock.MongoClient().db.notifications)
    notification_app = create_notification_app(
        config={"SECRET_KEY": "s" * 32, "DASHBOARD_SHARED_SECRET": "dashboard-secret"},
        dao=store,
    )
    store.create_many(["admin-1", "other"], "session_created", "Session")
    upstream = notification_app.test_client()

    class Response:
        def __init__(self, response):
            self.response = response

        def raise_for_status(self):
            if self.response.status_code >= 400:
                raise requests.HTTPError(str(self.response.status_code))

        def json(self):
            return self.response.get_json()

    def get(url, headers, timeout, allow_redirects):
        return Response(upstream.get(urlsplit(url).path, headers=headers))

    def post(url, headers, timeout, allow_redirects):
        return Response(upstream.post(urlsplit(url).path, headers=headers))

    monkeypatch.setattr("dashboard_svc.notification_handler.requests.get", get)
    monkeypatch.setattr("dashboard_svc.notification_handler.requests.post", post)

    assert client.get("/notification-unread-count").json == {"count": 1}
    page = client.get("/notification-center")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    token = re.search(r'data-csrf="([^"]+)"', html).group(1)
    assert 'id="notification-center-open"' in html
    assert 'id="notification-badge"' in html
    assert client.post("/notification-center/read").status_code == 400
    assert client.post("/notification-center/read", headers={"X-CSRFToken": token}).json == {"marked": 1}
    assert client.get("/notification-unread-count").json == {"count": 0}
    assert store.unread_count("other") == 1


def test_status_change_notifies_the_requester_from_the_stored_ticket(dashboard, sent):
    _, client, _ = dashboard

    response = client.post(
        "/help-tickets/ticket-1/notify",
        json={"recipient_id": "attacker-9"},
    )

    assert response.status_code == 202
    args, kwargs = sent[0]
    assert args == ("ticket_updated",)
    assert kwargs["recipient_id"] == "student-1"
    assert kwargs["actor_id"] == "admin-1"
    assert kwargs["ticket_id"] == "ticket-1"


@pytest.mark.parametrize("overrides", [
    {"level": "platform"},
    {"escalatedAt": "2026-01-01T00:00:00Z"},
])
def test_escalated_tickets_are_not_notified(dashboard, sent, overrides):
    _, client, state = dashboard
    state["ticket"] = ticket(**overrides)

    response = client.post("/help-tickets/ticket-1/notify")

    assert response.get_json() == {"sent": False}
    assert sent == []


@pytest.mark.parametrize("roles", [["tutor"], []])
def test_requesters_without_the_student_role_are_not_notified(dashboard, sent, roles):
    _, client, state = dashboard
    state["requester_roles"] = roles

    response = client.post("/help-tickets/ticket-1/notify")

    assert response.get_json() == {"sent": False}
    assert sent == []


def test_tutors_who_also_hold_the_student_role_are_notified(dashboard, sent):
    _, client, state = dashboard
    state["requester_roles"] = ["student", "tutor"]

    response = client.post("/help-tickets/ticket-1/notify")

    assert response.status_code == 202
    assert sent[0][1]["recipient_id"] == "student-1"


def test_only_admins_who_can_act_may_trigger_the_notification(dashboard, sent):
    _, client, state = dashboard
    state["ticket"] = ticket(canAct=False)

    response = client.post("/help-tickets/ticket-1/notify")

    assert response.status_code == 403
    assert sent == []
