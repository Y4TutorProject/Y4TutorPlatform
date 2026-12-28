import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import mongomock
import pytest

from reviews_svc.app import create_app
from reviews_svc.reviews_dao.MongoReviewsDAO import MongoReviewsDAO

EVENTS_SECRET = "events-secret"
DASHBOARD_SECRET = "dashboard-secret"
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
    return create_app({"EVENTS_SHARED_SECRET": EVENTS_SECRET, "DASHBOARD_SHARED_SECRET": DASHBOARD_SECRET},
                      dao=dao).test_client()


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


# Reviews (YGPT-120 to YGPT-123)

def ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).replace(microsecond=0).isoformat()


def complete(client, session_id="session-2", ended=None, student="student-1", tutor="tutor-1"):
    """A session that has just been completed, so its review window is open."""
    session = {**SESSION, "id": session_id, "studentId": student, "tutorId": tutor, "endTime": ended or ago(hours=1)}
    assert send(client, {"event": "session.completed", "session": session}).status_code == 200


def dashboard(client, method, path, payload=None, secret=DASHBOARD_SECRET):
    body = b"" if payload is None else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Dashboard-Signature"] = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.open(path, method=method, data=body or None, headers=headers)


def review(client, reviewer="student-1", session_id="session-2", rating=5, comment="Clear and patient."):
    return dashboard(client, "POST", "/reviews",
                     {"sessionId": session_id, "reviewerId": reviewer, "rating": rating, "comment": comment})


def test_student_reviews_their_tutor(client):
    complete(client)
    response = review(client)

    assert response.status_code == 201
    saved = response.get_json()["review"]
    assert {k: saved[k] for k in ("sessionId", "moduleId", "reviewerId", "revieweeId", "direction", "rating",
                                  "comment")} == {
        "sessionId": "session-2", "moduleId": "module-1", "reviewerId": "student-1", "revieweeId": "tutor-1",
        "direction": "student_to_tutor", "rating": 5, "comment": "Clear and patient."}
    assert saved["createdAt"] == saved["updatedAt"]


def test_tutor_reviews_their_student(client):
    complete(client)
    saved = review(client, reviewer="tutor-1", rating=4, comment=None).get_json()["review"]
    assert (saved["revieweeId"], saved["direction"], saved["comment"]) == ("student-1", "tutor_to_student", None)


def test_both_people_can_review_the_same_session(client, dao):
    complete(client)
    assert review(client).status_code == 201
    assert review(client, reviewer="tutor-1").status_code == 201
    assert dao.reviews.count_documents({}) == 2


def test_one_review_per_person_per_session(client, dao):
    complete(client)
    review(client)
    again = review(client, rating=1)
    assert again.status_code == 409
    assert again.get_json()["error"] == "You have already reviewed this session."
    assert dao.reviews.find_one({})["rating"] == 5


def test_only_completed_sessions_can_be_reviewed(client):
    response = review(client, session_id="never-completed")
    assert response.status_code == 404
    assert response.get_json()["error"] == "Only completed sessions can be reviewed."


def test_only_the_two_people_in_the_session_can_review_it(client, dao):
    complete(client)
    response = review(client, reviewer="someone-else")
    assert response.status_code == 403
    assert dao.reviews.count_documents({}) == 0


def test_reviews_close_after_the_window(client, dao):
    complete(client, ended=ago(days=15))
    response = review(client)
    assert response.status_code == 409
    assert response.get_json()["error"].startswith("Reviews for this session closed on ")
    assert dao.reviews.count_documents({}) == 0


def test_last_day_of_the_window_is_still_open(client):
    complete(client, ended=ago(days=13, hours=23))
    assert review(client).status_code == 201


@pytest.mark.parametrize("rating", [0, 6, 4.5, "5", True, None])
def test_rating_must_be_one_to_five_whole_stars(client, rating):
    complete(client)
    response = review(client, rating=rating)
    assert response.status_code == 400
    assert response.get_json()["error"] == "Choose a rating from 1 to 5 stars."


def test_comment_is_trimmed_and_blank_means_none(client):
    complete(client)
    assert review(client, comment="   ").get_json()["review"]["comment"] is None


def test_long_comment_says_how_long_it_is(client):
    complete(client)
    response = review(client, comment="a" * 1001)
    assert response.status_code == 400
    assert response.get_json()["error"] == "Keep the comment to 1000 characters. It has 1001."


@pytest.mark.parametrize("payload", [
    {"reviewerId": "student-1", "rating": 5},
    {"sessionId": "session-2", "rating": 5},
    {"sessionId": "session-2", "reviewerId": " ", "rating": 5},
    {"sessionId": "session-2", "reviewerId": "student-1", "rating": 5, "comment": 12},
])
def test_incomplete_reviews_are_refused(client, payload):
    complete(client)
    assert dashboard(client, "POST", "/reviews", payload).status_code == 400


@pytest.mark.parametrize("method, path", [
    ("POST", "/reviews"), ("GET", "/users/tutor-1/reviews"), ("GET", "/users/tutor-1/review-windows")])
@pytest.mark.parametrize("secret", [None, "wrong", EVENTS_SECRET])
def test_review_routes_must_be_signed_by_the_dashboard(client, method, path, secret):
    payload = {"sessionId": "s", "reviewerId": "r", "rating": 5} if method == "POST" else None
    assert dashboard(client, method, path, payload, secret).status_code == 401


def test_session_events_cannot_use_the_dashboard_secret(client):
    assert send(client, {"event": "session.completed", "session": SESSION}, DASHBOARD_SECRET).status_code == 401


def test_reviews_about_a_tutor_with_their_average(client):
    for n, rating in enumerate([5, 4, 4]):
        complete(client, f"s{n}", student=f"student-{n}")
        review(client, reviewer=f"student-{n}", session_id=f"s{n}", rating=rating)
    # The tutor's review of a student is about the student, so it isn't counted here.
    review(client, reviewer="tutor-1", session_id="s0", rating=1)

    data = dashboard(client, "GET", "/users/tutor-1/reviews").get_json()
    assert data["summary"] == {"count": 3, "average": 4.3}
    assert sorted(r["reviewerId"] for r in data["reviews"]) == ["student-0", "student-1", "student-2"]

    about_student = dashboard(client, "GET", "/users/student-0/reviews?as=student").get_json()
    assert about_student["summary"] == {"count": 1, "average": 1.0}
    assert about_student["reviews"][0]["direction"] == "tutor_to_student"


def test_nobody_reviewed_yet(client):
    assert dashboard(client, "GET", "/users/tutor-1/reviews").get_json() == {
        "reviews": [], "summary": {"count": 0, "average": None}}


def test_reviews_about_needs_tutor_or_student(client):
    assert dashboard(client, "GET", "/users/tutor-1/reviews?as=admin").status_code == 400


def test_open_windows_list_what_each_person_can_still_review(client):
    complete(client, "soon", ended=ago(days=10))
    complete(client, "later", ended=ago(hours=1))
    complete(client, "closed", ended=ago(days=20))
    complete(client, "not-theirs", student="student-9", tutor="tutor-9")
    review(client, session_id="later", reviewer="tutor-1")

    student = dashboard(client, "GET", "/users/student-1/review-windows").get_json()["windows"]
    assert [(w["sessionId"], w["role"], w["otherUserId"]) for w in student] == [
        ("soon", "student", "tutor-1"), ("later", "student", "tutor-1")]
    tutor = dashboard(client, "GET", "/users/tutor-1/review-windows").get_json()["windows"]
    assert [w["sessionId"] for w in tutor] == ["soon"]


# Ratings for several people at once (YGPT-88)

def test_ratings_for_several_tutors_at_once(client):
    for n, (student, tutor, rating) in enumerate([("s1", "t1", 5), ("s2", "t1", 2), ("s3", "t2", 4)]):
        complete(client, f"r{n}", student=student, tutor=tutor)
        review(client, reviewer=student, session_id=f"r{n}", rating=rating)
    review(client, reviewer="t1", session_id="r0", rating=1)  # about the student, so not counted

    response = dashboard(client, "POST", "/ratings", {"userIds": ["t1", "t2", "t3", "t1"], "as": "tutor"})
    assert response.status_code == 200
    assert response.get_json() == {"ratings": {
        "t1": {"count": 2, "average": 3.5}, "t2": {"count": 1, "average": 4.0}, "t3": {"count": 0, "average": None}}}
    students = dashboard(client, "POST", "/ratings", {"userIds": ["s1"], "as": "student"}).get_json()
    assert students == {"ratings": {"s1": {"count": 1, "average": 1.0}}}


@pytest.mark.parametrize("payload", [
    {"userIds": ["t1"]}, {"userIds": ["t1"], "as": "admin"}, {"userIds": "t1", "as": "tutor"},
    {"userIds": ["t1", ""], "as": "tutor"}, {"userIds": [f"t{n}" for n in range(201)], "as": "tutor"}, ["t1"]])
def test_ratings_requests_are_checked(client, payload):
    assert dashboard(client, "POST", "/ratings", payload).status_code == 400


def test_ratings_must_be_signed_by_the_dashboard(client):
    assert dashboard(client, "POST", "/ratings", {"userIds": ["t1"], "as": "tutor"}, "wrong").status_code == 401
