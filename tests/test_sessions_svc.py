import hashlib
import hmac
import json
from datetime import datetime, timezone

import mongomock
import pytest
import requests

from sessions_svc import accounts_client, events_client, worker
from sessions_svc.accounts_client import AccountsUnavailable, get_restrictions
from sessions_svc.app import create_app
from sessions_svc.sessions_dao.MongoSessionsDAO import MongoSessionsDAO

SECRET = "dashboard-secret"
MODERATION_SECRET = "moderation-secret"

EVENTS_SECRET = "events-secret"

OFFER = {
    "tutorId": "tutor-1",
    "studentId": "student-1",
    "moduleId": "module-1",
    "moduleName": "Databases",
    "startTime": "2999-12-01T10:00:00+00:00",
    "endTime": "2999-12-01T11:00:00+00:00",
    "price": 2500,
}


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr(
        "sessions_svc.sessions_dao.MongoSessionsDAO.MongoClient", mongomock.MongoClient,
    )
    return MongoSessionsDAO(uri="mongodb://localhost")


@pytest.fixture(autouse=True)
def accounts(monkeypatch):
    """What the users service says about people. Anyone not listed has no restrictions."""
    people = {}

    def lookup(config, user_id):
        answer = people.get(user_id, {"suspended": False, "tutorRemoved": False})
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("sessions_svc.app.get_restrictions", lookup)
    return people


@pytest.fixture
def sent(monkeypatch):
    """Records (url, body) for every event POST instead of making real requests."""
    calls = []

    class Ok:
        def raise_for_status(self):
            pass

    def fake_post(url, data, headers, timeout):
        calls.append((url, json.loads(data), headers))
        return Ok()

    monkeypatch.setattr(events_client.requests, "post", fake_post)
    return calls


def make_client(dao, **config):
    return create_app({"TESTING": True, "DASHBOARD_SHARED_SECRET": SECRET,
                       "MODERATION_SHARED_SECRET": MODERATION_SECRET,
                       "EVENTS_SHARED_SECRET": EVENTS_SECRET, **config}, dao=dao).test_client()


@pytest.fixture
def client(dao):
    return make_client(dao)


def signed_post(client, path, payload=None):
    body = json.dumps(payload or {}).encode()
    signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post(path, data=body, headers={
        "Content-Type": "application/json", "X-Dashboard-Signature": signature,
    })


def signed_get(client, path):
    signature = hmac.new(SECRET.encode(), b"", hashlib.sha256).hexdigest()
    return client.get(path, headers={"X-Dashboard-Signature": signature})


def offer(client, **changes):
    response = signed_post(client, "/proposals", {**OFFER, **changes})
    assert response.status_code == 201, response.json
    return response.json


def confirm(client, proposal_id, secret=EVENTS_SECRET):
    body = json.dumps({"proposalId": proposal_id}).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/internal/payments/confirm", data=body, headers={
        "Content-Type": "application/json", "X-Payments-Signature": signature})


def book(client, **changes):
    response = confirm(client, offer(client, **changes)["id"])
    assert response.status_code == 201
    return response.json


def start_in_the_past(dao, proposal_id):
    """Offers must start in the future, so move one back to test what happens afterwards."""
    times = {"startTime": "2020-01-01T10:00:00+00:00", "endTime": "2020-01-01T11:00:00+00:00"}
    dao.proposals.update_one({"id": proposal_id}, {"$set": times})
    dao.sessions.update_one({"id": proposal_id}, {"$set": times})


def waiting_events(dao):
    return [(entry["target"], entry["event"]) for data in dao.list_with_events() for entry in data["events"]]


# Signature check

def test_health_needs_no_signature(client):
    assert client.get("/health").status_code == 200


def test_requests_without_a_valid_signature_are_rejected(client):
    assert client.post("/proposals", json=OFFER).status_code == 401
    assert client.post("/proposals", json=OFFER, headers={"X-Dashboard-Signature": "wrong"}).status_code == 401
    assert client.get("/sessions/any").status_code == 401


def test_only_payments_can_confirm_an_offer(client, dao):
    proposal_id = offer(client)["id"]
    assert confirm(client, proposal_id, secret=SECRET).status_code == 401
    assert signed_post(client, "/internal/payments/confirm", {"proposalId": proposal_id}).status_code == 401
    assert dao.sessions.count_documents({}) == 0


# Offers

def test_an_offer_does_not_book_a_session(client, dao):
    created = offer(client)
    assert created["status"] == "open"
    assert signed_get(client, f"/proposals/{created['id']}").json == created
    assert dao.sessions.count_documents({}) == 0


def test_offer_times_are_saved_in_utc(client):
    created = offer(client, startTime="2999-07-01T10:00:00.123+01:00", endTime="2999-07-01T11:00:00Z")
    assert created["startTime"] == "2999-07-01T09:00:00+00:00"
    assert created["endTime"] == "2999-07-01T11:00:00+00:00"


@pytest.mark.parametrize("changes", [
    {"tutorId": None},
    {"moduleName": " "},
    {"studentId": "tutor-1"},
    {"price": 49},
    {"price": 100_001},
    {"price": 1250.5},
    {"price": True},
    {"startTime": "2999-12-01T10:00:00"},
    {"startTime": "2020-12-01T10:00:00+00:00"},
    {"startTime": "soon"},
    {"endTime": OFFER["startTime"]},
    {"endTime": "2999-12-02T10:00:00+00:00"},
])
def test_bad_offers_are_refused(client, dao, changes):
    assert signed_post(client, "/proposals", {**OFFER, **changes}).status_code == 400
    assert dao.proposals.count_documents({}) == 0


@pytest.mark.parametrize("user_id, status", [("student-1", "declined"), ("tutor-1", "withdrawn")])
def test_either_person_can_close_an_offer(client, user_id, status):
    proposal_id = offer(client)["id"]
    path = f"/proposals/{proposal_id}/close"
    assert signed_post(client, path, {"userId": "someone-else"}).status_code == 403
    assert signed_post(client, path, {"userId": user_id}).json["status"] == status
    assert signed_post(client, path, {"userId": user_id}).status_code == 409
    # Someone who paid at the same moment is refunded by payments.
    assert confirm(client, proposal_id).status_code == 409


def test_missing_offers_are_404(client):
    assert signed_get(client, "/proposals/missing").status_code == 404
    assert signed_post(client, "/proposals/missing/close", {"userId": "tutor-1"}).status_code == 404
    assert confirm(client, "missing").status_code == 404


def test_list_shows_offers_with_their_sessions(client):
    waiting = offer(client)
    booked = book(client, startTime="2999-12-05T10:00:00+00:00", endTime="2999-12-05T11:00:00+00:00")
    offer(client, tutorId="tutor-2", studentId="student-2")
    for user_id in ("tutor-1", "student-1"):
        listed = signed_get(client, f"/users/{user_id}/sessions").json["proposals"]
        assert [(item["id"], item["session"] and item["session"]["status"]) for item in listed] == [
            (booked["id"], "booked"), (waiting["id"], None)]


# Booking a paid offer

def test_confirming_books_the_session_once(client, dao):
    created = book(client)
    assert created["status"] == "booked"
    assert created["price"] == 2500
    assert dao.get_proposal(created["id"])["status"] == "confirmed"

    again = confirm(client, created["id"])
    assert (again.status_code, again.json) == (200, created)
    assert dao.sessions.count_documents({}) == 1
    assert signed_get(client, f"/sessions/{created['id']}").json == created


def test_confirming_finishes_an_attempt_that_stopped_halfway(client, dao):
    proposal_id = offer(client)["id"]
    dao.move_proposal(proposal_id, "confirmed")
    assert confirm(client, proposal_id).status_code == 201


def test_an_offer_that_has_started_cannot_be_booked(client, dao):
    proposal_id = offer(client)["id"]
    start_in_the_past(dao, proposal_id)
    assert confirm(client, proposal_id).status_code == 409
    assert dao.get_proposal(proposal_id)["status"] == "failed"


def test_get_missing_session_is_404(client):
    assert signed_get(client, "/sessions/missing").status_code == 404


# Cancelling

@pytest.mark.parametrize("user_id, who", [("student-1", "student"), ("tutor-1", "tutor")])
def test_either_person_can_cancel(client, user_id, who):
    path = f"/sessions/{book(client)['id']}/cancel"
    assert signed_post(client, path, {"userId": "someone-else"}).status_code == 403
    assert signed_post(client, path).status_code == 403
    response = signed_post(client, path, {"userId": user_id})
    assert response.status_code == 200
    assert (response.json["status"], response.json["cancelledBy"]) == ("cancelled", who)
    assert datetime.fromisoformat(response.json["cancelledAt"]) <= datetime.now(timezone.utc)
    assert signed_post(client, path, {"userId": user_id}).status_code == 409


def test_a_started_session_cannot_be_cancelled(client, dao):
    session_id = book(client)["id"]
    start_in_the_past(dao, session_id)
    assert signed_post(client, f"/sessions/{session_id}/cancel", {"userId": "student-1"}).status_code == 409
    assert dao.get_session(session_id).status.value == "booked"


def test_cancelling_a_missing_session_is_404(client):
    assert signed_post(client, "/sessions/missing/cancel", {"userId": "student-1"}).status_code == 404


# Worker: completing sessions and sending events

URLS = {"REVIEWS_API_URL": "http://reviews", "PAYMENTS_API_URL": "http://payments"}


def test_no_events_are_saved_when_urls_are_not_set(client, dao):
    book(client)
    assert waiting_events(dao) == []


def test_ended_sessions_are_completed(dao):
    client = make_client(dao, **URLS)
    ended, upcoming = book(client)["id"], book(client)["id"]
    start_in_the_past(dao, ended)
    worker.complete_ended(dao, client.application.config, datetime.now(timezone.utc))
    assert dao.get_session(ended).status.value == "completed"
    assert dao.get_session(upcoming).status.value == "booked"


def test_events_go_to_the_right_services_once(dao, sent):
    client = make_client(dao, **URLS)
    config = client.application.config
    completed = book(client)["id"]
    start_in_the_past(dao, completed)
    worker.complete_ended(dao, config, datetime.now(timezone.utc))
    cancelled = book(client)["id"]
    signed_post(client, f"/sessions/{cancelled}/cancel", {"userId": "student-1"})
    assert sent == []  # only the worker sends them

    assert worker.send_saved_events(dao, config) is True
    assert [(url, body["event"]) for url, body, _ in sent] == [
        ("http://payments/events/sessions", "session.booked"),
        ("http://reviews/events/sessions", "session.completed"),
        ("http://payments/events/sessions", "session.completed"),
        ("http://payments/events/sessions", "session.booked"),
        ("http://payments/events/sessions", "session.cancelled"),
    ]
    assert sent[-1][1]["session"]["cancelledBy"] == "student"
    worker.send_saved_events(dao, config)
    assert len(sent) == 5


def test_events_are_signed(dao, sent):
    client = make_client(dao, **URLS)
    book(client)
    worker.send_saved_events(dao, client.application.config)
    _, body, headers = sent[0]
    raw = json.dumps(body, separators=(",", ":")).encode()
    assert headers["X-Sessions-Signature"] == hmac.new(EVENTS_SECRET.encode(), raw, hashlib.sha256).hexdigest()


def test_failed_events_are_sent_again_without_holding_up_other_services(dao, sent, monkeypatch):
    client = make_client(dao, **URLS)
    config = client.application.config
    session_id = book(client)["id"]
    start_in_the_past(dao, session_id)
    worker.complete_ended(dao, config, datetime.now(timezone.utc))
    working_post = events_client.requests.post

    def payments_down(url, **kwargs):
        if "payments" in url:
            raise requests.ConnectionError("payments is down")
        return working_post(url, **kwargs)

    monkeypatch.setattr(events_client.requests, "post", payments_down)
    assert worker.send_saved_events(dao, config) is False
    assert [url for url, _, _ in sent] == ["http://reviews/events/sessions"]
    assert waiting_events(dao) == [("PAYMENTS_API_URL", "session.booked"), ("PAYMENTS_API_URL", "session.completed")]

    monkeypatch.setattr(events_client.requests, "post", working_post)
    assert worker.send_saved_events(dao, config) is True
    assert [body["event"] for _, body, _ in sent[1:]] == ["session.booked", "session.completed"]
    assert waiting_events(dao) == []


# Suspended, banned and removed people (YGPT-116)

RESTRICTED = [
    ("tutor-1", {"suspended": True, "tutorRemoved": False}),
    ("tutor-1", {"suspended": False, "tutorRemoved": True}),
    ("tutor-1", None),
    ("student-1", {"suspended": True, "tutorRemoved": False}),
    ("student-1", None),
]


@pytest.mark.parametrize("person, answer", RESTRICTED)
def test_restricted_people_cannot_be_offered_or_booked(client, dao, accounts, person, answer):
    proposal_id = offer(client)["id"]
    accounts[person] = answer
    assert signed_post(client, "/proposals", OFFER).status_code == (403 if person == "tutor-1" else 409)
    assert confirm(client, proposal_id).status_code == 409
    assert dao.sessions.count_documents({}) == 0


def test_booking_waits_while_accounts_cannot_be_checked(client, accounts):
    proposal_id = offer(client)["id"]
    accounts["tutor-1"] = AccountsUnavailable("down")
    assert signed_post(client, "/proposals", OFFER).status_code == 503
    assert confirm(client, proposal_id).status_code == 503
    del accounts["tutor-1"]
    assert confirm(client, proposal_id).status_code == 201


def test_removed_tutor_can_still_book_as_a_student(client, accounts):
    accounts["student-1"] = {"suspended": False, "tutorRemoved": True}
    book(client)


def test_account_lookup(monkeypatch):
    config = {"USERS_API_URL": "http://users/", "COLLEGE_SYNC_TOKEN": "token"}
    reply = requests.Response()

    def fake_get(url, headers, timeout):
        assert (url, headers) == ("http://users/internal/users/a%2Fb/restrictions", {"X-College-Sync-Token": "token"})
        return reply

    monkeypatch.setattr(accounts_client.requests, "get", fake_get)
    reply.status_code, reply._content = 200, b'{"suspended": true, "tutor_removed": false}'
    assert get_restrictions(config, "a/b") == {"suspended": True, "tutorRemoved": False}
    reply.status_code = 404
    assert get_restrictions(config, "a/b") is None
    for reply.status_code, reply._content in ((401, b"{}"), (200, b"{}"), (200, b"oops")):
        with pytest.raises(AccountsUnavailable):
            get_restrictions(config, "a/b")
    with pytest.raises(AccountsUnavailable):
        get_restrictions({}, "a/b")


def cancel_upcoming(client, secret=MODERATION_SECRET, **changes):
    body = json.dumps({"userId": "tutor-1", "ticketId": "t1", "tutorOnly": False, **changes}).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/internal/cancel-upcoming", data=body, headers={
        "Content-Type": "application/json", "X-Moderation-Signature": signature})


def test_only_upcoming_sessions_are_cancelled(dao):
    client = make_client(dao, PAYMENTS_API_URL="http://payments")
    teaching = book(client)["id"]
    learning = book(client, tutorId="tutor-2", studentId="tutor-1")["id"]
    kept = [book(client)["id"], book(client, tutorId="tutor-2")["id"]]
    start_in_the_past(dao, kept[0])
    dao.sessions.update_many({}, {"$set": {"events": []}})

    response = cancel_upcoming(client)
    assert {s["id"] for s in response.json["sessions"]} == {teaching, learning}
    assert {(s["status"], s["cancelledBy"]) for s in response.json["sessions"]} == {("cancelled", "admin")}
    assert [dao.get_session(i).status.value for i in kept] == ["booked", "booked"]
    assert waiting_events(dao) == [("PAYMENTS_API_URL", "session.cancelled")] * 2

    # Asking again gives the same answer without saving the events twice.
    assert cancel_upcoming(client).json == response.json
    assert len(waiting_events(dao)) == 2
    assert cancel_upcoming(client, ticketId="t2").json == {"sessions": []}


def test_tutor_only_keeps_sessions_they_attend_as_a_student(client, dao):
    teaching = book(client)["id"]
    learning = book(client, tutorId="tutor-2", studentId="tutor-1")["id"]
    assert [s["id"] for s in cancel_upcoming(client, tutorOnly=True).json["sessions"]] == [teaching]
    assert dao.get_session(learning).status.value == "booked"


def test_cancelling_upcoming_sessions_is_checked(client):
    assert cancel_upcoming(client, secret=SECRET).status_code == 401
    assert signed_post(client, "/internal/cancel-upcoming", {}).status_code == 401
    for changes in ({"userId": ""}, {"ticketId": None}, {"tutorOnly": "yes"}):
        assert cancel_upcoming(client, **changes).status_code == 400
