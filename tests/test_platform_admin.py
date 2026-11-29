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


@pytest.mark.parametrize("email", ["nobody@example.com", "not-an-email"])
def test_script_fails_for_unknown_or_invalid_email(app, signup, script, email, capsys):
    signup()

    assert script.main([email], dao=app.extensions["users_dao"]) == 1
    assert capsys.readouterr().err
    assert roles_for(app, ACCOUNT["email"]) == ["student"]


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
                college_id=college_id, roles=roles, preferences_completed=True)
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
