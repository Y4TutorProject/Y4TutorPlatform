"""Acting against reported users, and undoing it (YGPT-113, YGPT-115)."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest

from test_moderation_svc import SECRET, dao  # noqa: F401
from test_moderation_tickets import COLLEGE_ADMIN, CSRF, OTHER_ADMIN, PLATFORM_ADMIN, STUDENT, accounts, auth, client, payments, post, report, sessions, ticket  # noqa: F401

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
    assert set(warning) == {"id", "type", "message", "createdAt"}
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
    {"action": "delete"}, {"action": ["warn"]}, {"action": "remove_tutor"}, {"action": "warn"}, {"action": "warn", "userMessage": "  "},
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


# Bans, removing tutor status and undoing restrictions (YGPT-115)

def restricted(status="active", tutor_removed=False, can_undo=True):
    return (200, {"users": [{"id": "tutor-1", "username": "sam", "status": status, "college_id": "college-1",
                             "tutor_removed": tutor_removed, "can_reinstate": can_undo, "can_restore_tutor": can_undo}]})


def test_ban_changes_the_account_and_stops_open_chats(client, auth):
    filed = report(client)
    resolution = resolve(client, filed, action="ban").json["resolution"]
    assert auth.changes == [("tutor-1", "ban")]
    assert (resolution["action"], resolution["suspendedUser"]) == ("ban", False)
    assert can_send(client)["suspendedAt"] == resolution["at"]


def test_removed_tutor_is_told_why(client, auth):
    resolve(client, report(client), action="remove_tutor", userMessage="Missed sessions.")
    assert auth.changes == [("tutor-1", "remove-tutor")]
    assert can_send(client) == {"mutedUntil": None, "suspendedAt": None}
    auth.user = REPORTED
    (notice,) = client.get("/sanctions/me").json["warnings"]
    assert (notice["type"], notice["message"]) == ("remove_tutor", "Missed sessions.")
    assert post(client, f"/sanctions/me/{notice['id']}/acknowledge").status_code == 200
    assert client.get("/sanctions/me").json["warnings"] == []


@pytest.mark.parametrize("action", ["ban", "remove_tutor"])
@pytest.mark.parametrize("code", [403, 409])
def test_refused_account_changes_leave_the_ticket_open(client, auth, dao, action, code):
    auth.change_reply = (code, {"error": "No."})
    filed = report(client)
    response = resolve(client, filed, action=action, userMessage="x")
    assert (response.status_code, response.json["error"]) == (code, "Ticket not changed: No.")
    assert ticket(client, filed["ticketId"])["status"] == "open"
    assert dao.sanctions.count_documents({}) == 0


def test_restrictions_are_listed_with_their_ticket(client, auth):
    assert client.get("/restrictions").json == {"restrictions": []}
    removed = report(client, targetId="a")
    resolve(client, removed, action="remove_tutor", userMessage="x")
    banned = report(client, targetId="b")
    resolve(client, banned, action="ban")
    auth.restricted_reply = restricted("banned", tutor_removed=True, can_undo=False)
    listed = client.get("/restrictions").json["restrictions"]
    assert [(r["type"], r["ticketId"], r["byUsername"], r["canUndo"]) for r in listed] == [
        ("banned", banned["ticketId"], "admin1", False), ("tutor_removed", removed["ticketId"], "admin1", False)]
    # Restricted some other way, or on a ticket this admin cannot open.
    auth.restricted_reply = restricted("suspended")
    (other,) = client.get("/restrictions").json["restrictions"]
    assert (other["type"], other["username"], other["ticketId"], other["at"]) == ("suspended", "sam", None, None)
    auth.restricted_reply = (503, {})
    assert client.get("/restrictions").status_code == 502


def test_lifting_a_ban_covers_earlier_suspensions_and_is_recorded(client, auth, sessions):
    tickets = [report(client, targetId=action) for action in ("suspend", "ban")]
    for filed, action in zip(tickets, ("suspend", "ban")):
        resolve(client, filed, action=action)
    auth.user = PLATFORM_ADMIN
    assert post(client, "/restrictions/tutor-1/undo", {"type": "banned"}).status_code == 200
    assert auth.changes[-1] == ("tutor-1", "reinstate")
    assert sessions.released == ["tutor-1"]  # sessions held during a chargeback review wait for their choice
    assert can_send(client)["suspendedAt"] is None
    for filed in tickets:
        resolution = ticket(client, filed["ticketId"])["resolution"]
        assert resolution["undoneAt"] and resolution["undoneByUsername"] == "platform"


def test_restoring_tutor_status_removes_the_notice_but_not_warnings(client, auth):
    resolve(client, report(client, targetId="a"), action="remove_tutor", userMessage="x")
    resolve(client, report(client, targetId="b"), action="warn", userMessage="y")
    assert post(client, "/restrictions/tutor-1/undo", {"type": "tutor_removed"}).status_code == 200
    assert auth.changes[-1] == ("tutor-1", "restore-tutor")
    auth.user = REPORTED
    assert [w["type"] for w in client.get("/sanctions/me").json["warnings"]] == ["warn"]


def test_undo_is_checked(client, auth):
    filed = report(client)
    resolve(client, filed, action="ban")
    assert client.post("/restrictions/tutor-1/undo", json={"type": "banned"}).status_code == 400  # needs a CSRF token
    for body in ({}, {"type": "muted"}, {"type": ["banned"]}):
        assert post(client, "/restrictions/tutor-1/undo", body).status_code == 400
    auth.change_reply = (403, {"error": "Only platform administrators can lift a ban."})
    response = post(client, "/restrictions/tutor-1/undo", {"type": "banned"})
    assert (response.status_code, response.json["error"]) == (403, "Only platform administrators can lift a ban.")
    assert "undoneAt" not in ticket(client, filed["ticketId"])["resolution"]
    auth.user = STUDENT
    assert client.get("/restrictions").status_code == 403
    assert post(client, "/restrictions/tutor-1/undo", {"type": "banned"}).status_code == 403


# Cancelling sessions (YGPT-116)

def session(session_id, tutor, student):
    return {"id": session_id, "tutorId": tutor, "studentId": student, "startTime": "2030-01-01T10:00:00+00:00"}


def test_ban_cancels_sessions_and_tells_the_other_person(client, auth, sessions):
    sessions.cancelled = [session("x1", "tutor-1", "student-7"), session("x2", "tutor-8", "tutor-1")]
    auth.check_reply = (200, {"user": {"username": "sam"}})
    filed = report(client, reportedUsername=None)
    assert resolve(client, filed, action="ban", note="private").json["resolution"]["cancelledSessions"] == 2
    assert sessions.calls == [("tutor-1", filed["ticketId"], False)]
    for user_id, session_id in (("student-7", "x1"), ("tutor-8", "x2")):
        auth.user = {**REPORTED, "id": user_id}
        (notice,) = client.get("/sanctions/me").json["warnings"]
        assert (notice["id"], notice["type"], notice["message"]) == (session_id, "session_cancelled", None)
        assert notice["session"] == {"startTime": "2030-01-01T10:00:00+00:00", "withUsername": "sam"}
        assert post(client, f"/sanctions/me/{session_id}/acknowledge").status_code == 200
        assert client.get("/sanctions/me").json["warnings"] == []


def test_removed_tutors_only_lose_sessions_they_teach(client, sessions):
    filed = report(client)
    resolve(client, filed, action="remove_tutor", userMessage="x")
    assert sessions.calls == [("tutor-1", filed["ticketId"], True)]


@pytest.mark.parametrize("action", [{}, {"action": "suspend"}, {"action": "warn", "userMessage": "x"}])
def test_other_outcomes_keep_sessions(client, sessions, action):
    assert resolve(client, report(client), **action).json["resolution"]["cancelledSessions"] == 0
    assert sessions.calls == []


def test_refused_ban_keeps_sessions(client, auth, sessions):
    auth.change_reply = (403, {"error": "No."})
    assert resolve(client, report(client), action="ban").status_code == 403
    assert sessions.calls == []


def test_ticket_stays_open_to_retry_if_sessions_are_not_cancelled(client, sessions):
    filed = report(client)
    sessions.down = True
    response = resolve(client, filed, action="ban")
    assert response.status_code == 502
    assert "Resolve the ticket again" in response.json["error"]
    assert ticket(client, filed["ticketId"])["status"] == "open"
    sessions.down = False
    assert resolve(client, filed, action="ban").status_code == 200
