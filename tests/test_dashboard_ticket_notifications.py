import json
import sys
from io import BytesIO
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard_svc"))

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
        "routes.help_tickets.send_ticket_update_notification",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    return calls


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
