"""Who an admin may act against and reinstate, checked by the users API."""
import pytest

from support import COLLEGE_ID
from test_auth import ACCOUNT, PASSWORD, app, client, post, registration_app, registration_client, signup  # noqa: F401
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


def sign_in(app, name, password=PASSWORD):
    client = app.test_client()
    response = post(client, "/auth/login", {"email": f"{name}@example.com", "password": password})
    return client, response.status_code


def act(client, people, name, change):
    return post(client, f"/users/{people[name]}/{change}", {}).status_code


def test_only_platform_admins_can_ban_and_lift_bans(app, people):
    platform, _ = sign_in(app, "platform")
    admin, _ = sign_in(app, "admin")
    student, _ = sign_in(app, "student")
    assert act(admin, people, "student", "ban") == 403
    assert student.get("/users/me").status_code == 200

    assert act(platform, people, "student", "ban") == 200
    assert student.get("/users/me").status_code == 401
    assert sign_in(app, "student")[1] == 401
    # A college admin cannot lift it, or swap it for a suspension and lift that.
    assert act(admin, people, "student", "reinstate") == 403
    assert act(admin, people, "student", "suspend") == 409
    assert app.extensions["users_dao"].get_user(people["student"]).status.value == "banned"

    assert act(platform, people, "student", "reinstate") == 200
    assert sign_in(app, "student")[1] == 200
    assert act(platform, people, "student", "reinstate") == 409
    for name in ("platform", "platform2"):
        assert act(platform, people, name, "ban") == 403


def test_college_admins_can_lift_suspensions_in_their_college(app, people):
    platform, _ = sign_in(app, "platform")
    admin, _ = sign_in(app, "admin")
    for name in ("student", "elsewhere", "admin2"):
        assert act(platform, people, name, "suspend") == 200
    assert act(admin, people, "student", "reinstate") == 200
    assert act(admin, people, "elsewhere", "reinstate") == 404
    assert act(admin, people, "admin2", "reinstate") == 403


def test_lifting_a_suspension_does_not_verify_an_email(app, people):
    app.extensions["users_dao"].collection.update_one(
        {"id": people["student"]}, {"$set": {"status": "suspended", "email_verified": False}})
    platform, _ = sign_in(app, "platform")
    assert act(platform, people, "student", "reinstate") == 200
    assert app.extensions["users_dao"].get_user(people["student"]).status.value == "pending_verification"


def test_banned_email_cannot_sign_up_again(app, client, signup, registration_client):
    user = signup().json["user"]
    app.extensions["users_service"].change_status(user["id"], "banned")
    assert post(registration_client, "/auth/signup", {**ACCOUNT, "username": "another_name"}).status_code == 409


def test_removed_tutor_stays_removed_until_restored(app, people, monkeypatch):
    monkeypatch.setattr(app.extensions["module_roles_client"], "has_tutor_module", lambda user: True)
    platform, _ = sign_in(app, "platform")
    admin, _ = sign_in(app, "admin")
    assert act(admin, people, "tutor", "remove-tutor") == 403
    assert act(platform, people, "tutor", "remove-tutor") == 200

    # Their modules still say tutor, but signing in does not bring it back.
    tutor, status = sign_in(app, "tutor")
    assert status == 200
    user = tutor.get("/users/me").json["user"]
    assert (user["roles"], user["tutor_removed"]) == (["student"], True)
    assert act(platform, people, "tutor", "remove-tutor") == 200  # a retry is safe
    assert act(platform, people, "student", "remove-tutor") == 409

    assert act(admin, people, "tutor", "restore-tutor") == 403
    assert act(platform, people, "tutor", "restore-tutor") == 200
    assert set(tutor.get("/users/me").json["user"]["roles"]) == {"student", "tutor"}
    assert act(platform, people, "tutor", "restore-tutor") == 409


def test_restricted_list_is_scoped_and_says_what_can_be_undone(app, people):
    platform, _ = sign_in(app, "platform")
    admin, _ = sign_in(app, "admin")
    student, _ = sign_in(app, "student")
    assert student.get("/users/restricted").status_code == 403
    act(platform, people, "student", "suspend")
    act(platform, people, "elsewhere", "ban")
    act(platform, people, "admin2", "suspend")
    act(platform, people, "tutor", "remove-tutor")

    def listed(client):
        return {u["username"]: (u["status"], u["tutor_removed"], u["can_reinstate"], u["can_restore_tutor"])
                for u in client.get("/users/restricted").json["users"]}

    assert listed(platform) == {
        "admin2": ("suspended", False, True, True), "elsewhere": ("banned", False, True, True),
        "student": ("suspended", False, True, True), "tutor": ("active", True, True, True)}
    assert listed(admin) == {
        "admin2": ("suspended", False, False, False), "student": ("suspended", False, True, False),
        "tutor": ("active", True, True, False)}


def test_removed_tutor_lookup_needs_the_service_token(app, client, people):
    app.config["COLLEGE_SYNC_TOKEN"] = "service-secret"
    platform, _ = sign_in(app, "platform")
    act(platform, people, "tutor", "remove-tutor")
    path = f"/internal/college/{COLLEGE_ID}/removed-tutors"
    assert client.get(path).status_code == 401
    headers = {"X-College-Sync-Token": "service-secret"}
    assert client.get(path, headers=headers).json == {"user_ids": [people["tutor"]]}
    assert client.get(path.replace(COLLEGE_ID, OTHER_COLLEGE), headers=headers).json == {"user_ids": []}
    app.config["COLLEGE_SYNC_TOKEN"] = ""
    assert client.get(path, headers={"X-College-Sync-Token": ""}).status_code == 401


def test_booking_restrictions_need_the_service_token(app, client, people):
    app.config["COLLEGE_SYNC_TOKEN"] = "service-secret"
    headers = {"X-College-Sync-Token": "service-secret"}

    def restrictions(name):
        return client.get(f"/internal/users/{people[name]}/restrictions", headers=headers).json

    assert client.get(f"/internal/users/{people['tutor']}/restrictions").status_code == 401
    assert client.get("/internal/users/unknown/restrictions", headers=headers).status_code == 404
    platform, _ = sign_in(app, "platform")
    act(platform, people, "student", "suspend")
    act(platform, people, "elsewhere", "ban")
    act(platform, people, "tutor", "remove-tutor")
    assert restrictions("admin") == {"suspended": False, "tutor_removed": False}
    assert restrictions("student") == {"suspended": True, "tutor_removed": False}
    assert restrictions("elsewhere") == {"suspended": True, "tutor_removed": False}
    assert restrictions("tutor") == {"suspended": False, "tutor_removed": True}


def test_a_chargeback_puts_an_account_under_review(app, client, people):
    app.config["COLLEGE_SYNC_TOKEN"] = "service-secret"
    headers = {"X-College-Sync-Token": "service-secret"}
    path = f"/internal/users/{people['student']}/review"
    assert client.post(path).status_code == 401
    assert client.post("/internal/users/unknown/review", headers=headers).status_code == 404
    assert client.post(path, headers=headers).json["user"]["status"] == "suspended"
    assert client.post(path, headers=headers).json["user"]["status"] == "suspended"  # again is safe
    restrictions = client.get(f"/internal/users/{people['student']}/restrictions", headers=headers).json
    assert restrictions["suspended"] is True
    # A ban is not turned back into a suspension.
    platform, _ = sign_in(app, "platform")
    act(platform, people, "elsewhere", "ban")
    assert client.post(f"/internal/users/{people['elsewhere']}/review", headers=headers).json["user"]["status"] == "banned"
