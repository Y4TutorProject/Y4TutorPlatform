import hashlib
import hmac
import json

import mongomock
import pytest

from reviews_svc.app import create_app
from reviews_svc.reviews_dao.MongoReviewsDAO import MongoReviewsDAO

EVENTS_SECRET = "events-secret"
SESSION = {"id": "session-1", "tutorId": "tutor-1", "studentId": "student-1", "moduleId": "module-1",
           "startTime": "2026-12-01T10:00:00+00:00", "endTime": "2026-12-01T11:00:00+00:00",
           "status": "completed", "price": 2500}


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr("reviews_svc.reviews_dao.MongoReviewsDAO.MongoClient", mongomock.MongoClient)
    dao = MongoReviewsDAO(uri="mongodb://localhost")
    dao.setup_database()
    return dao


@pytest.fixture
def client(dao):
    return create_app({"EVENTS_SHARED_SECRET": EVENTS_SECRET}, dao=dao).test_client()


def send(client, payload, secret=EVENTS_SECRET):
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Sessions-Signature"] = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/events/sessions", data=body, headers=headers)


def test_health(client):
    assert client.get("/health").get_json() == {"status": "healthy"}


def test_completed_session_opens_a_window_for_its_student_and_tutor(client, dao):
    response = send(client, {"event": "session.completed", "session": SESSION})

    assert response.status_code == 200
    assert response.get_json() == {"received": True, "opened": True}
    window = dao.get_window("session-1")
    assert window["studentId"] == "student-1"
    assert window["tutorId"] == "tutor-1"
    assert window["moduleId"] == "module-1"
    assert window["sessionEndedAt"] == "2026-12-01T11:00:00+00:00"
    assert window["closesAt"] == "2026-12-15T11:00:00+00:00"


def test_window_length_comes_from_the_setting(dao):
    client = create_app({"EVENTS_SHARED_SECRET": EVENTS_SECRET, "REVIEW_WINDOW_DAYS": "3"}, dao=dao).test_client()
    send(client, {"event": "session.completed", "session": SESSION})
    assert dao.get_window("session-1")["closesAt"] == "2026-12-04T11:00:00+00:00"


def test_end_time_in_another_timezone_is_stored_in_utc(client, dao):
    send(client, {"event": "session.completed", "session": {**SESSION, "endTime": "2026-12-01T12:00:00+01:00"}})
    assert dao.get_window("session-1")["sessionEndedAt"] == "2026-12-01T11:00:00+00:00"


def test_unreadable_end_time_counts_from_when_the_event_arrived(client, dao):
    send(client, {"event": "session.completed", "session": {**SESSION, "endTime": "not a time"}})
    window = dao.get_window("session-1")
    assert window["sessionEndedAt"] == window["openedAt"]


def test_a_resent_event_keeps_the_first_window(client, dao):
    send(client, {"event": "session.completed", "session": SESSION})
    again = send(client, {"event": "session.completed", "session": {**SESSION, "endTime": "2026-12-09T11:00:00+00:00"}})

    assert again.status_code == 200
    assert again.get_json()["opened"] is False
    assert dao.get_window("session-1")["closesAt"] == "2026-12-15T11:00:00+00:00"
    assert dao.windows.count_documents({}) == 1


@pytest.mark.parametrize("secret", [None, "wrong-secret"])
def test_events_must_be_signed_by_sessions(client, dao, secret):
    assert send(client, {"event": "session.completed", "session": SESSION}, secret).status_code == 401
    assert dao.get_window("session-1") is None


def test_no_secret_set_refuses_every_event(dao):
    client = create_app({"EVENTS_SHARED_SECRET": ""}, dao=dao).test_client()
    assert send(client, {"event": "session.completed", "session": SESSION}, "").status_code == 401


@pytest.mark.parametrize("payload", [
    {"event": "session.booked", "session": SESSION},
    {"event": "session.completed"},
    {"event": "session.completed", "session": {**SESSION, "studentId": ""}},
    {"event": "session.completed", "session": {**SESSION, "tutorId": None}},
    {"event": "session.completed", "session": {k: v for k, v in SESSION.items() if k != "id"}},
    ["not", "an", "object"],
])
def test_bad_events_are_refused(client, dao, payload):
    assert send(client, payload).status_code == 400
    assert dao.windows.count_documents({}) == 0


@pytest.mark.parametrize("days", ["0", "-1", "two", None])
def test_window_length_must_be_a_positive_number_of_days(dao, days):
    with pytest.raises(RuntimeError):
        create_app({"REVIEW_WINDOW_DAYS": days}, dao=dao)


def test_sessions_svc_sends_completed_events_to_reviews():
    from sessions_svc.events_client import SESSION_COMPLETED, events_to_send

    config = {"EVENTS_SHARED_SECRET": "x", "REVIEWS_API_URL": "http://reviews_svc:5000"}
    assert {"event": SESSION_COMPLETED, "target": "REVIEWS_API_URL"} in events_to_send(config, SESSION_COMPLETED)
