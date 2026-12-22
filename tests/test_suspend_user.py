import pytest

from users_svc.credentials import hash_password
from users_svc.Objects.User import User
from test_auth import PASSWORD, app, client, post  # noqa: F401
from support import COLLEGE_ID

OTHER_COLLEGE = "00000000-0000-4000-8000-000000000009"


@pytest.fixture
def people(app):
    """Accounts that can sign in with PASSWORD, keyed by name."""
    dao = app.extensions["users_dao"]
    accounts = {
        "platform": dict(roles=["platform_admin"]),
        "platform2": dict(roles=["platform_admin"]),
        "admin": dict(roles=["college_admin"], college_id=COLLEGE_ID),
        "admin2": dict(roles=["college_admin"], college_id=COLLEGE_ID),
        "student": dict(roles=["student"], college_id=COLLEGE_ID),
        "tutor": dict(roles=["student", "tutor"], college_id=COLLEGE_ID),
        "elsewhere": dict(roles=["student"], college_id=OTHER_COLLEGE),
    }
    users = {}
    for name, extra in accounts.items():
        user = User(name, hash_password(PASSWORD), f"{name}@example.com", learning_preferences_completed=True,
                    teaching_preferences_completed=True, **extra)
        dao.add_user(user)
        users[name] = str(user.id)
    return users


def sign_in(client, name):
    response = post(client, "/auth/login", {"email": f"{name}@example.com", "password": PASSWORD})
    assert response.status_code == 200, response.json


def suspend(client, user_id):
    return post(client, f"/users/{user_id}/suspend", {})


def status_of(app, user_id):
    return app.extensions["users_dao"].get_user(user_id).status.value


def test_platform_admin_can_suspend_any_college_user(app, client, people):
    sign_in(client, "platform")
    for name in ("student", "admin", "elsewhere"):
        response = suspend(client, people[name])
        assert response.status_code == 200
        assert response.json["user"] == {"id": people[name], "status": "suspended"}
        assert status_of(app, people[name]) == "suspended"


def test_college_admin_can_suspend_students_and_tutors_in_their_college(app, client, people):
    sign_in(client, "admin")
    assert suspend(client, people["student"]).status_code == 200
    assert suspend(client, people["tutor"]).status_code == 200
    assert status_of(app, people["tutor"]) == "suspended"


def test_college_admin_cannot_suspend_outside_their_college_or_admins(app, client, people):
    sign_in(client, "admin")
    assert suspend(client, people["elsewhere"]).status_code == 404
    assert suspend(client, people["admin2"]).status_code == 403
    assert suspend(client, people["platform"]).status_code == 403
    for name in ("elsewhere", "admin2", "platform"):
        assert status_of(app, people[name]) == "active"


def test_nobody_can_suspend_themselves_or_a_platform_admin(app, client, people):
    sign_in(client, "platform")
    assert suspend(client, people["platform"]).status_code == 403
    assert suspend(client, people["platform2"]).status_code == 403
    assert status_of(app, people["platform2"]) == "active"


def test_non_admins_cannot_suspend(app, client, people):
    sign_in(client, "student")
    assert suspend(client, people["tutor"]).status_code == 403
    assert status_of(app, people["tutor"]) == "active"


def test_unknown_user_is_404(client, people):
    sign_in(client, "platform")
    assert suspend(client, "not-a-user").status_code == 404


def test_suspend_needs_sign_in_and_csrf(client, people):
    assert suspend(client, people["student"]).status_code == 401
    sign_in(client, "platform")
    assert client.post(f"/users/{people['student']}/suspend", json={}).status_code == 400


def test_suspended_user_is_signed_out(app, client, people):
    student = app.test_client()
    sign_in(student, "student")
    assert student.get("/users/me").status_code == 200

    sign_in(client, "platform")
    suspend(client, people["student"])
    assert student.get("/users/me").status_code == 401
