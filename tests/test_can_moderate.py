"""Who an admin may warn, mute or suspend, checked by the users API."""
import pytest

from support import COLLEGE_ID
from test_auth import PASSWORD, app, client, post  # noqa: F401
from users_svc.credentials import hash_password
from users_svc.Objects.User import User

OTHER_COLLEGE = "00000000-0000-4000-8000-000000000009"
ACCOUNTS = {
    "platform": dict(roles=["platform_admin"]),
    "platform2": dict(roles=["platform_admin"]),
    "admin": dict(roles=["college_admin"], college_id=COLLEGE_ID),
    "admin2": dict(roles=["college_admin"], college_id=COLLEGE_ID),
    "student": dict(roles=["student"], college_id=COLLEGE_ID),
    "tutor": dict(roles=["student", "tutor"], college_id=COLLEGE_ID),
    "elsewhere": dict(roles=["student"], college_id=OTHER_COLLEGE),
}


@pytest.fixture
def people(app):
    users = {}
    for name, extra in ACCOUNTS.items():
        user = User(name, hash_password(PASSWORD), f"{name}@example.com", **extra)
        app.extensions["users_dao"].add_user(user)
        users[name] = str(user.id)
    return users


@pytest.mark.parametrize("who, expected", [
    ("platform", {"platform": 403, "platform2": 403, "admin": 200, "student": 200, "elsewhere": 200}),
    ("admin", {"admin": 403, "admin2": 403, "platform": 403, "student": 200, "tutor": 200, "elsewhere": 404}),
    ("student", {"tutor": 403, "student": 403}),
])
def test_check_and_suspend_follow_the_same_rules(app, client, people, who, expected):
    assert client.get(f"/users/{people['student']}/can-moderate").status_code == 401
    assert post(client, "/auth/login", {"email": f"{who}@example.com", "password": PASSWORD}).status_code == 200
    assert client.get("/users/not-a-user/can-moderate").status_code == (403 if who == "student" else 404)
    dao = app.extensions["users_dao"]
    for name, status in expected.items():
        response = client.get(f"/users/{people[name]}/can-moderate")
        assert response.status_code == status, name
        assert status != 200 or response.json["user"] == {"id": people[name], "username": name}
        assert dao.get_user(people[name]).status.value == "active"  # checking changes nothing
        assert post(client, f"/users/{people[name]}/suspend", {}).status_code == status, name
        assert dao.get_user(people[name]).status.value == ("suspended" if status == 200 else "active")
