import json
from io import BytesIO

import pytest

from dashboard_svc.app import create_app


def _sets(learning_visual=2, teaching_visual=8):
    return {
        "learning": {"styles": {"visual": learning_visual}, "availability": "morning", "location": "online"},
        "teaching": {"styles": {"visual": teaching_visual}, "availability": "evening", "location": "in_person"},
    }


def _client(monkeypatch, user):
    app = create_app({
        "TESTING": True, "SECRET_KEY": "test-key", "WTF_CSRF_ENABLED": False,
        "USERS_API_URL": "http://users.test",
    })
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")
    monkeypatch.setattr(app.extensions["users_opener"], "open",
                        lambda *args, **kwargs: BytesIO(json.dumps({"user": user}).encode()))
    return client


@pytest.mark.parametrize("completed", [False, True])
def test_account_renders_identity_and_preferences(monkeypatch, completed):
    user = {
        "username": "student<001>", "email": "student@example.test",
        "roles": ["student"], "email_verified": True,
        "learning_preferences_completed": completed, "preferences": _sets(),
    }
    response = _client(monkeypatch, user).get("/account")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'id="account-username">student&lt;001&gt;</dd>' in html
    assert 'id="account-email">student@example.test</dd>' in html
    assert ('Edit' if completed else 'Set up') + ' your learning preferences</a>' in html
    assert 'href="/preferences?type=learning"' in html
    assert "teaching preferences" not in html
    assert html.count('id="logout-button"') == 1
    assert html.count('id="account-logout-button"') == 1
    assert html.count('id="form-status"') == 1
    assert response.headers["Cache-Control"] == "no-store"


def test_account_requires_login():
    client = create_app({"TESTING": True}).test_client()
    response = client.get("/account")
    assert response.status_code == 302
    assert response.location == "/login"


def test_tutor_account_shows_teaching_preferences(monkeypatch):
    user = {
        "username": "tutor", "email": "tutor@example.test",
        "roles": ["tutor"], "email_verified": True,
        "learning_preferences_completed": True, "teaching_preferences_completed": True,
        "preferences": _sets(),
    }
    response = _client(monkeypatch, user).get("/account")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert '<h2 id="preferences-title">Teaching preferences</h2>' in html
    assert '<span>8<span class="profile-score-max"> / 10</span></span>' in html
    assert 'href="/preferences?type=teaching">Edit your teaching preferences</a>' in html
    assert "Evening" in html and "In Person" in html


def test_account_preference_set_follows_active_role(monkeypatch):
    user = {
        "username": "both", "email": "both@example.test",
        "roles": ["student", "tutor"], "email_verified": True,
        "learning_preferences_completed": True, "teaching_preferences_completed": True,
        "preferences": _sets(),
    }
    client = _client(monkeypatch, user)

    for role, kind, score in [("tutor", "teaching", 8), ("student", "learning", 2), ("tutor", "teaching", 8)]:
        assert client.post(f"/dashboard/switch/{role}").status_code == 302
        html = client.get("/account").get_data(as_text=True)
        assert f'<h2 id="preferences-title">{kind.capitalize()} preferences</h2>' in html
        assert f'href="/preferences?type={kind}">Edit your {kind} preferences</a>' in html
        assert f'<span>{score}<span class="profile-score-max"> / 10</span></span>' in html
