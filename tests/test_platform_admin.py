import importlib.util
import uuid
from pathlib import Path

import pytest

from users_svc.Objects.User import User
from test_auth import ACCOUNT, PASSWORD, app, client, login, post, registration_app, registration_client, signup  # noqa: F401
from test_lms_import import integration  # noqa: F401
from test_college_auth import services  # noqa: F401
from test_manual_academics import setup_manual  # noqa: F401
from dashboard_svc.routes.account import can_manage_college, is_platform_admin

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "make_platform_admin.py"


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("make_platform_admin", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def roles_for(app, email):
    return app.extensions["users_dao"].collection.find_one({"email": email})["roles"]


# Granting the role

def test_script_grants_platform_admin_and_keeps_other_roles(app, client, signup, script):
    signup()
    dao = app.extensions["users_dao"]

    assert script.main([" STUDENT@Example.com "], dao=dao) == 0
    assert roles_for(app, ACCOUNT["email"]) == ["student", "platform_admin"]

    assert script.main([ACCOUNT["email"]], dao=dao) == 0
    assert roles_for(app, ACCOUNT["email"]) == ["student", "platform_admin"]


def test_script_removes_platform_admin(app, signup, script):
    signup()
    dao = app.extensions["users_dao"]
    script.main([ACCOUNT["email"]], dao=dao)

    assert script.main([ACCOUNT["email"], "--remove"], dao=dao) == 0
    assert roles_for(app, ACCOUNT["email"]) == ["student"]


def test_script_rejects_invalid_email(app, signup, script, capsys):
    signup()

    assert script.main(["not-an-email"], dao=app.extensions["users_dao"]) == 1
    assert capsys.readouterr().err
    assert roles_for(app, ACCOUNT["email"]) == ["student"]


def test_script_remove_fails_for_unknown_email(app, script, capsys):
    assert script.main(["nobody@example.com", "--remove"], dao=app.extensions["users_dao"]) == 1
    assert "No account found" in capsys.readouterr().err


def test_script_creates_first_platform_admin(app, client, script, monkeypatch):
    monkeypatch.setattr(script, "getpass", lambda prompt: PASSWORD)

    assert script.main(["first@platform.test", "--username", "first_admin"], dao=app.extensions["users_dao"]) == 0

    response = login(client, email="first@platform.test")
    assert response.status_code == 200
    user = response.json["user"]
    assert user["roles"] == ["platform_admin"]
    assert user["username"] == "first_admin"
    assert user["college_id"] is None
    assert user["username_completed"] is True and user["preferences_completed"] is True


def test_script_does_not_create_account_when_passwords_differ(app, script, monkeypatch, capsys):
    answers = iter([PASSWORD, "something else entirely"])
    monkeypatch.setattr(script, "getpass", lambda prompt: next(answers))

    assert script.main(["first@platform.test"], dao=app.extensions["users_dao"]) == 1
    assert "do not match" in capsys.readouterr().err
    assert app.extensions["users_dao"].get_user_by_email("first@platform.test") is None


def test_platform_admin_is_the_active_role_after_login(app, client, signup, script):
    signup()
    script.main([ACCOUNT["email"]], dao=app.extensions["users_dao"])

    response = login(client)
    assert response.status_code == 200
    assert response.json["active_role"] == "platform_admin"
    assert "platform_admin" in response.json["user"]["roles"]


# Nobody can sign up as a platform admin

def test_signup_cannot_choose_platform_admin_account_type(signup):
    assert signup(account_type="platform_admin").status_code == 400


def test_signup_ignores_requested_platform_admin_role(registration_client):
    response = post(registration_client, "/auth/signup", {
        "email": "administrator@college.test", "password": PASSWORD,
        "account_type": "college_admin", "roles": ["platform_admin"],
    })
    assert response.status_code == 201
    assert response.json["user"]["roles"] == ["college_admin"]


# College admins only reach their own college

def add_actor(s, roles, college_id):
    user = User(f"actor_{uuid.uuid4().hex[:8]}", "unused", f"{uuid.uuid4().hex[:8]}@other.test",
                college_id=college_id, roles=roles,
                learning_preferences_completed=True, teaching_preferences_completed=True)
    s["users_app"].extensions["users_dao"].add_user(user)
    s["actor"](user.id)
    return user


def college_requests(s):
    return {
        "academic": s["college"].get(s["base"], headers=s["headers"]),
        "users": s["users"].get(f"/college/{s['id']}/users"),
        "lms": s["lms"].get(f"/college/{s['id']}/lms/connection", headers=s["headers"]),
    }


def test_owning_college_admin_can_reach_their_college(setup_manual):
    statuses = {name: r.status_code for name, r in college_requests(setup_manual).items()}
    assert statuses == {"academic": 200, "users": 200, "lms": 200}


def test_admin_of_another_college_is_refused(setup_manual):
    add_actor(setup_manual, ["college_admin"], str(uuid.uuid4()))

    statuses = {name: r.status_code for name, r in college_requests(setup_manual).items()}
    assert statuses == {"academic": 403, "users": 403, "lms": 403}


def test_college_admin_role_in_same_college_without_ownership_is_refused(setup_manual):
    add_actor(setup_manual, ["college_admin"], setup_manual["id"])

    statuses = {name: r.status_code for name, r in college_requests(setup_manual).items()}
    assert statuses == {"academic": 403, "users": 403, "lms": 403}


def test_platform_admin_cannot_use_college_admin_routes(setup_manual):
    add_actor(setup_manual, ["platform_admin"], None)

    statuses = {name: r.status_code for name, r in college_requests(setup_manual).items()}
    assert statuses == {"academic": 403, "users": 403, "lms": 403}


# Dashboard checks

@pytest.mark.parametrize("user, platform, college", [
    ({"roles": ["platform_admin"]}, True, False),
    ({"roles": ["student", "platform_admin"], "college_id": "c1"}, True, False),
    ({"roles": ["college_admin"], "college_id": "c1"}, False, True),
    ({"roles": ["college_admin"]}, False, False),
    ({"roles": None}, False, False),
])
def test_dashboard_role_checks(user, platform, college):
    assert is_platform_admin(user) is platform
    assert can_manage_college(user) is college


# Users service platform endpoints

@pytest.fixture
def platform_admin(app, client, signup):
    """Sign in the test account as a student who is also a platform admin."""
    signup()
    app.extensions["users_dao"].set_platform_admin(ACCOUNT["email"])
    assert login(client).status_code == 200
    return client


NEW_ADMIN = {"email": "second@platform.test", "username": "second_admin", "password": PASSWORD}


def test_platform_endpoints_refuse_other_roles(client, signup):
    signup()
    login(client)

    assert client.get("/platform/summary").status_code == 403
    assert client.get("/platform/admins").status_code == 403
    assert post(client, "/platform/admins", NEW_ADMIN).status_code == 403


def test_platform_endpoints_require_sign_in(client):
    assert client.get("/platform/summary").status_code == 401
    assert post(client, "/platform/admins", NEW_ADMIN).status_code == 401


def test_platform_summary_counts_accounts(platform_admin, signup):
    signup(username="other_student", email="other@example.com")

    summary = platform_admin.get("/platform/summary").json["summary"]
    assert summary["total"] == 2
    assert summary["by_role"] == {"student": 2, "platform_admin": 1}
    assert summary["by_status"] == {"active": 2}
    from support import COLLEGE_ID
    assert summary["colleges"][COLLEGE_ID] == {"total": 2, "students": 2, "tutors": 0, "admins": 0}


def test_platform_admin_creates_another_platform_admin(platform_admin, app):
    response = post(platform_admin, "/platform/admins", NEW_ADMIN)

    assert response.status_code == 201
    assert response.json["admin"]["username"] == "second_admin"
    assert "passhash" not in response.json["admin"]
    admins = platform_admin.get("/platform/admins").json["admins"]
    assert [a["email"] for a in admins] == ["second@platform.test", ACCOUNT["email"]]

    other = app.test_client()
    signed_in = login(other, email=NEW_ADMIN["email"])
    assert signed_in.status_code == 200
    assert signed_in.json["user"]["roles"] == ["platform_admin"]


@pytest.mark.parametrize("overrides", [
    {"email": "not-an-email"}, {"username": "No Spaces"}, {"password": "short"}, {"password": None},
])
def test_create_platform_admin_validates_details(platform_admin, overrides):
    response = post(platform_admin, "/platform/admins", {**NEW_ADMIN, **overrides})
    assert response.status_code == 400
    assert response.json["error"]


@pytest.mark.parametrize("overrides", [{"email": ACCOUNT["email"]}, {"username": ACCOUNT["username"]}])
def test_create_platform_admin_rejects_taken_email_or_username(platform_admin, overrides):
    assert post(platform_admin, "/platform/admins", {**NEW_ADMIN, **overrides}).status_code == 409


def test_create_platform_admin_requires_csrf(platform_admin):
    assert platform_admin.post("/platform/admins", json=NEW_ADMIN).status_code == 400


# College service platform endpoint

def test_platform_colleges_lists_every_status_for_platform_admins(services):
    from college_svc.Objects.College import College
    users_app, users, colleges, dao, sign_in, copy_session, user = services
    dao.add_college(College(uuid.uuid4(), "Active College", "active.test"))
    dao.add_college(College(uuid.uuid4(), "Closed College", "closed.test", status="suspended"))

    assert colleges.get("/platform/colleges").status_code == 401
    sign_in()
    copy_session()
    assert colleges.get("/platform/colleges").status_code == 403

    users_app.extensions["users_dao"].set_platform_admin(user["email"])
    response = colleges.get("/platform/colleges")
    assert response.status_code == 200
    assert [(c["name"], c["status"]) for c in response.json["colleges"]] == [
        ("Active College", "active"), ("Closed College", "suspended")]
