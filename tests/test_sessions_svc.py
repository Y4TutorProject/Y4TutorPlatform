import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone

import mongomock
import pytest
import requests

from sessions_svc import events_client, worker
from sessions_svc.app import create_app
from sessions_svc.sessions_dao.MongoSessionsDAO import MongoSessionsDAO

SECRET = "dashboard-secret"
MODERATION_SECRET = "moderation-secret"
STUDENT_REQUESTS_SECRET = "student-requests-secret"
EVENTS_SECRET = "events-secret"

SESSION = {
    "id": "session-1",
    "request_id": "request-1",
    "tutorId": "tutor-1",
    "studentId": "student-1",
    "moduleId": "module-1",
    "startTime": "2999-12-01T10:00:00+00:00",
    "endTime": "2999-12-01T11:00:00+00:00",
    "price": 2500,
}


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr(
        "sessions_svc.sessions_dao.MongoSessionsDAO.MongoClient", mongomock.MongoClient,
    )
    dao = MongoSessionsDAO(uri="mongodb://localhost")
    dao.setup_database()
    return dao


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
                       "STUDENT_REQUESTS_SHARED_SECRET": STUDENT_REQUESTS_SECRET,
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


def student_requests_post(client, path, payload, secret=STUDENT_REQUESTS_SECRET):
    body = json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(path, data=body, headers={
        "Content-Type": "application/json", "X-Student-Requests-Signature": signature})


def payments_post(client, path, payload, secret=EVENTS_SECRET):
    body = json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(path, data=body, headers={
        "Content-Type": "application/json", "X-Payments-Signature": signature})


def book(client, **changes):
    payload = {**SESSION, **changes, "id": changes.get("id", str(uuid.uuid4()))}
    response = student_requests_post(client, "/internal/sessions", payload)
    assert response.status_code == 201
    return response.json


def start_in_the_past(dao, session_id):
    """Move a session into the past to test time-dependent behavior."""
    times = {"startTime": "2020-01-01T10:00:00+00:00", "endTime": "2020-01-01T11:00:00+00:00"}
    dao.sessions.update_one({"id": session_id}, {"$set": times})


def waiting_events(dao):
    return [(entry["target"], entry["event"]) for data in dao.list_with_events() for entry in data["events"]]


# Signature check

def test_health_needs_no_signature(client):
    assert client.get("/health").status_code == 200


def test_requests_without_a_valid_signature_are_rejected(client):
    assert client.post("/internal/sessions", json=SESSION).status_code == 401
    assert student_requests_post(client, "/internal/sessions", SESSION, secret=SECRET).status_code == 401
    assert client.get("/sessions/any").status_code == 401


def test_student_request_service_can_create_a_session_once(client, dao):
    created = book(client)
    assert created["status"] == "booked"
    assert created["price"] == 2500
    assert dao.sessions.count_documents({}) == 1

    again = student_requests_post(client, "/internal/sessions", {
        **SESSION, "id": created["id"],
    })
    assert (again.status_code, again.json) == (200, created)
    assert dao.sessions.count_documents({}) == 1
    assert signed_get(client, f"/sessions/{created['id']}").json == created


def test_payments_confirms_only_sessions_already_created(client):
    created = book(client)
    confirmed = payments_post(client, "/internal/payments/confirm", {"proposalId": created["id"]})
    assert (confirmed.status_code, confirmed.json) == (200, created)
    assert payments_post(client, "/internal/payments/confirm", {"proposalId": "missing"}).status_code == 404
    assert payments_post(client, "/internal/payments/confirm", {"proposalId": created["id"]},
                         secret=SECRET).status_code == 401


def test_session_creation_validates_input_and_normalizes_times(client, dao):
    created = student_requests_post(client, "/internal/sessions", {
        **SESSION,
        "id": "normalized",
        "startTime": "2999-07-01T10:00:00.123+01:00",
        "endTime": "2999-07-01T11:00:00Z",
        "status": "cancelled",
    })
    assert created.status_code == 201
    assert created.json["status"] == "booked"
    assert created.json["startTime"] == "2999-07-01T09:00:00+00:00"
    assert created.json["endTime"] == "2999-07-01T11:00:00+00:00"

    for changes in (
        {"tutorId": ""},
        {"studentId": "tutor-1"},
        {"startTime": "2999-12-01T10:00:00"},
        {"startTime": "2020-12-01T10:00:00+00:00"},
        {"startTime": "soon"},
        {"endTime": SESSION["startTime"]},
        {"endTime": "2999-12-02T10:00:00+00:00"},
        {"price": True},
        {"price": 49},
    ):
        response = student_requests_post(client, "/internal/sessions", {
            **SESSION, "id": str(uuid.uuid4()), **changes,
        })
        assert response.status_code == 400
    assert dao.sessions.count_documents({}) == 1


def test_list_shows_all_user_sessions_in_legacy_wrapper(client):
    first = book(client, id="first", startTime="2999-12-01T10:00:00+00:00")
    second = book(client, id="second", startTime="2999-12-05T10:00:00+00:00",
                  endTime="2999-12-05T11:00:00+00:00")
    book(client, id="other", tutorId="tutor-2", studentId="student-2")

    listed = signed_get(client, "/users/tutor-1/sessions").json
    assert [session["id"] for session in listed["sessions"]] == [second["id"], first["id"]]
    assert [item["id"] for item in listed["proposals"]] == [second["id"], first["id"]]
    assert listed["proposals"][0]["session"] == second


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


# Test button

def test_completing_early_is_only_for_development(client, dao):
    session_id = book(client)["id"]
    assert signed_post(client, f"/test/sessions/{session_id}/complete", {"userId": "student-1"}).status_code == 404
    assert dao.get_session(session_id).status.value == "booked"


def test_completing_early(dao):
    client = make_client(dao, DEV_MODE=True, PAYMENTS_API_URL="http://payments")
    path = f"/test/sessions/{book(client)['id']}/complete"
    assert signed_post(client, path, {"userId": "someone-else"}).status_code == 403
    assert signed_post(client, path, {"userId": "student-1"}).json["status"] == "completed"
    assert signed_post(client, path, {"userId": "student-1"}).status_code == 409
    assert waiting_events(dao)[-1] == ("PAYMENTS_API_URL", "session.completed")
    assert signed_post(client, "/test/sessions/missing/complete", {"userId": "student-1"}).status_code == 404
