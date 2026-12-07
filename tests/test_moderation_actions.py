"""Warning, muting and suspending reported users (YGPT-113)."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest

from test_moderation_svc import SECRET, dao  # noqa: F401
from test_moderation_tickets import COLLEGE_ADMIN, CSRF, OTHER_ADMIN, PLATFORM_ADMIN, STUDENT, auth, client, post, report, ticket  # noqa: F401

REPORTED = {"id": "tutor-1", "username": "tutor", "roles": ["tutor"], "college_id": "college-1", "email_verified": True}


def resolve(client, filed, **action):
    return post(client, f"/tickets/{filed['ticketId']}/status", {"status": "resolved", **action})


def can_send(client, user_id="tutor-1", secret=SECRET):
    body = json.dumps({"userId": user_id}).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    response = client.post("/internal/can-send", data=body, content_type="application/json",
                           headers={"X-Moderation-Signature": signature})
    return response.json if response.status_code == 200 else response.status_code


def muted_until(client, user_id="tutor-1"):
    return can_send(client, user_id)["mutedUntil"]


def test_warning_is_shown_until_acknowledged(client, auth):
    filed = report(client)
    response = resolve(client, filed, action="warn", userMessage=" Be polite. ", note="private")
    assert response.status_code == 200
    resolution = response.json["resolution"]
    assert (resolution["action"], resolution["userMessage"], resolution["suspendedUser"]) == ("warn", "Be polite.", False)
    assert muted_until(client) is None

    auth.user = REPORTED
    mine = client.get("/sanctions/me").json
    (warning,) = mine["warnings"]
    assert mine["mute"] is None
    assert set(warning) == {"id", "message", "createdAt"}
    assert warning["message"] == "Be polite."
    path = f"/sanctions/me/{warning['id']}/acknowledge"
    assert client.post(path, json={}).status_code == 400  # needs a CSRF token
    assert client.post(path, json={}, headers=CSRF).status_code == 200
    assert client.get("/sanctions/me").json["warnings"] == []


def test_people_only_see_and_acknowledge_their_own_warnings(client, auth):
    filed = report(client)
    resolve(client, filed, action="warn", userMessage="Be polite.")
    auth.user = {**REPORTED, "id": "someone-else"}
    assert client.get("/sanctions/me").json == {"warnings": [], "mute": None}
    assert post(client, f"/sanctions/me/{filed['ticketId']}/acknowledge").status_code == 404
    client.delete_cookie("tutor_session")
    assert client.get("/sanctions/me").status_code == 401


def test_mute_lasts_for_the_chosen_days(client, auth, dao):
    response = resolve(client, report(client), action="mute", muteDays=7, userMessage="No spam.")
    until = response.json["resolution"]["mutedUntil"]
    remaining = datetime.fromisoformat(until) - datetime.now(timezone.utc)
    assert timedelta(days=6, hours=23) < remaining <= timedelta(days=7)
    assert muted_until(client) == until
    assert muted_until(client, "student-1") is None
    auth.user = REPORTED
    assert client.get("/sanctions/me").json == {"warnings": [], "mute": {"message": "No spam.", "expiresAt": until}}

    dao.sanctions.update_many({}, {"$set": {"expiresAt": "2026-01-01T00:00:00+00:00"}})
    assert muted_until(client) is None
    assert client.get("/sanctions/me").json["mute"] is None


def test_longest_mute_counts(client):
    long = resolve(client, report(client, targetId="a"), action="mute", muteDays=30, userMessage="x")
    resolve(client, report(client, targetId="b"), action="mute", muteDays=1, userMessage="x")
    assert muted_until(client) == long.json["resolution"]["mutedUntil"]


def test_send_check_must_be_signed(client):
    assert can_send(client, secret="wrong") == 401


def test_send_check_includes_the_latest_suspension(client):
    assert can_send(client) == {"mutedUntil": None, "suspendedAt": None}
    resolve(client, report(client, targetId="a"), action="suspend")
    latest = resolve(client, report(client, targetId="b"), action="suspend")
    assert can_send(client) == {"mutedUntil": None, "suspendedAt": latest.json["resolution"]["at"]}
    assert can_send(client, "student-1")["suspendedAt"] is None


@pytest.mark.parametrize("body", [
    {"action": "ban"}, {"action": ["warn"]}, {"action": "warn"}, {"action": "warn", "userMessage": "  "},
    {"action": "warn", "userMessage": "x" * 1001}, {"action": "mute", "userMessage": "x"},
    {"action": "mute", "userMessage": "x", "muteDays": 2}, {"action": "mute", "userMessage": "x", "muteDays": True},
    {"action": "warn", "userMessage": "x", "status": "dismissed"},
])
def test_invalid_actions_change_nothing(client, dao, body):
    filed = report(client)
    assert resolve(client, filed, **body).status_code == 400
    assert ticket(client, filed["ticketId"])["status"] == "open"
    assert dao.sanctions.count_documents({}) == 0


@pytest.mark.parametrize("reply, status", [((403, {"error": "No."}), 403), ((404, {}), 404), ((500, {}), 502)])
def test_refused_actions_change_nothing(client, auth, dao, reply, status):
    auth.check_reply = reply
    filed = report(client)
    assert resolve(client, filed, action="warn", userMessage="x").status_code == status
    assert ticket(client, filed["ticketId"])["status"] == "open"
    assert dao.sanctions.count_documents({}) == 0


def test_platform_admins_can_act_on_escalated_tickets(client, auth):
    filed = report(client)
    post(client, f"/tickets/{filed['ticketId']}/escalate")
    auth.user = PLATFORM_ADMIN
    assert resolve(client, filed, action="mute", muteDays=1, userMessage="x").status_code == 200
    assert muted_until(client)


# Listing and ending mutes

def mute(client, days=7, **changes):
    filed = report(client, **changes)
    assert resolve(client, filed, action="mute", muteDays=days, userMessage="No spam.").status_code == 200
    return filed


def muted_users(client):
    response = client.get("/mutes")
    assert response.status_code == 200, response.json
    return [person["userId"] for person in response.json["mutes"]]


def test_admins_see_muted_users_they_are_responsible_for(client, auth, dao):
    filed = mute(client, reportedUsername="tutor")
    resolve(client, report(client, targetId="warned", reportedUserId="tutor-3"), action="warn", userMessage="x")
    auth.user = OTHER_ADMIN
    mute(client, days=30, targetId="b", reportedUserId="tutor-2", collegeId="college-2")
    assert muted_users(client) == ["tutor-2"]
    auth.user = PLATFORM_ADMIN
    assert muted_users(client) == ["tutor-2", "tutor-1"]
    auth.user = COLLEGE_ADMIN
    (person,) = client.get("/mutes").json["mutes"]
    assert (person["username"], person["collegeId"], person["ticketId"], person["message"], person["mutedByUsername"]) == (
        "tutor", "college-1", filed["ticketId"], "No spam.", "admin1")
    assert person["mutedUntil"] == muted_until(client)

    dao.sanctions.update_many({}, {"$set": {"expiresAt": "2026-01-01T00:00:00+00:00"}})
    assert muted_users(client) == []


@pytest.mark.parametrize("admin", [COLLEGE_ADMIN, PLATFORM_ADMIN])
def test_unmuting_ends_every_mute_and_is_recorded(client, auth, admin):
    filed = mute(client, days=1)
    mute(client, days=30, targetId="again")
    assert muted_users(client) == ["tutor-1"]  # listed once
    auth.user = admin
    assert post(client, "/mutes/tutor-1/end").status_code == 200
    assert muted_until(client) is None
    assert muted_users(client) == []
    resolution = ticket(client, filed["ticketId"])["resolution"]
    assert resolution["unmutedAt"] and resolution["unmutedByUsername"] == admin["username"]
    assert post(client, "/mutes/tutor-1/end").status_code == 404
    auth.user = REPORTED
    assert client.get("/sanctions/me").json["mute"] is None


def test_only_the_right_admins_can_unmute(client, auth):
    mute(client)
    assert client.post("/mutes/tutor-1/end", json={}).status_code == 400  # needs a CSRF token
    auth.user = OTHER_ADMIN
    assert post(client, "/mutes/tutor-1/end").status_code == 404
    for user in (STUDENT, REPORTED):
        auth.user = user
        assert client.get("/mutes").status_code == 403
        assert post(client, "/mutes/tutor-1/end").status_code == 403
    auth.user = {**COLLEGE_ADMIN, "id": "tutor-1"}  # a muted admin
    assert post(client, "/mutes/tutor-1/end").status_code == 403
    assert muted_until(client)


def test_missing_names_are_looked_up_and_saved(client, auth):
    filed = mute(client)
    auth.check_reply = (503, {})
    assert client.get("/mutes").json["mutes"][0]["username"] is None
    auth.check_reply = (200, {"user": {"id": "tutor-1", "username": "sam"}})
    assert client.get("/mutes").json["mutes"][0]["username"] == "sam"
    assert ticket(client, filed["ticketId"])["reportedUsername"] == "sam"


def test_tickets_get_missing_names(client, auth):
    filed = report(client)
    report(client, targetId="named", reportedUserId="tutor-2", reportedUsername="kept")
    auth.check_reply = (403, {})
    assert ticket(client, filed["ticketId"])["reportedUsername"] is None
    auth.check_reply = (200, {"user": {"id": "tutor-1", "username": "sam"}})
    assert {t["reportedUsername"] for t in client.get("/tickets").json["tickets"]} == {"sam", "kept"}
    auth.check_reply = (503, {})  # saved, so not looked up again
    assert ticket(client, filed["ticketId"])["reportedUsername"] == "sam"
