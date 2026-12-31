import json
from io import BytesIO

import pytest
import requests

from dashboard_svc.app import create_app

STUDENT = {"id": "student-1", "username": "student", "roles": ["student"], "email_verified": True,
           "college_id": "college-1"}


class FakeResponse:
    def __init__(self, status_code, data):
        self.status_code, self._data = status_code, data

    def json(self):
        return self._data


class Services:
    """Stands in for reviews_svc and the users API. `calls` records requests to reviews_svc."""

    def __init__(self):
        self.calls, self.replies = [], {}

    def reviews(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        reply = self.replies.get((method, path), FakeResponse(200, {"ok": True}))
        if isinstance(reply, Exception):
            raise reply
        return reply

    def open(self, upstream, timeout):
        path = upstream.full_url.split(".test", 1)[1]
        if path == "/users/me":
            data = {"user": STUDENT}
        else:
            user_id = path.rsplit("/", 1)[1]
            data = {"user": {"id": user_id, "username": f"name-{user_id}"}}
        return BytesIO(json.dumps(data).encode())


@pytest.fixture
def services(monkeypatch):
    services = Services()
    monkeypatch.setattr("dashboard_svc.routes.reviews.reviews_request", services.reviews)
    return services


@pytest.fixture
def frontend(monkeypatch, services):
    app = create_app({"TESTING": True, "SECRET_KEY": "test-key", "WTF_CSRF_ENABLED": False,
                      "USERS_API_URL": "http://users.test", "DASHBOARD_SHARED_SECRET": "secret"})
    monkeypatch.setattr(app.extensions["users_opener"], "open", services.open)
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")
    return client


def test_review_is_left_as_the_signed_in_person(frontend, services):
    services.replies[("POST", "/reviews")] = FakeResponse(201, {"review": {"rating": 4}})
    response = frontend.post("/reviews", json={"sessionId": "s1", "rating": 4, "comment": "Good",
                                               "reviewerId": "someone-else"})
    assert response.status_code == 201
    assert services.calls == [("POST", "/reviews", {"sessionId": "s1", "reviewerId": "student-1",
                                                    "rating": 4, "comment": "Good", "collegeId": "college-1"})]


def test_review_errors_are_passed_on(frontend, services):
    services.replies[("POST", "/reviews")] = FakeResponse(409, {"error": "You have already reviewed this session."})
    response = frontend.post("/reviews", json={"sessionId": "s1", "rating": 4})
    assert (response.status_code, response.json["error"]) == (409, "You have already reviewed this session.")


def test_reviews_down_says_try_again(frontend, services):
    services.replies[("POST", "/reviews")] = requests.ConnectionError()
    response = frontend.post("/reviews", json={"sessionId": "s1", "rating": 4})
    assert response.status_code == 502
    assert response.json["error"] == "This is unavailable right now. Try again soon."


def test_pending_reviews_have_the_other_persons_name(frontend, services):
    services.replies[("GET", "/users/student-1/review-windows")] = FakeResponse(200, {"windows": [
        {"sessionId": "s1", "role": "student", "otherUserId": "tutor-1", "closesAt": "2027-01-11T10:00:00+00:00"}]})
    [window] = frontend.get("/reviews/pending").json["windows"]
    assert (window["sessionId"], window["displayName"]) == ("s1", "name-tutor-1")


def test_reviews_about_a_tutor_have_reviewer_names(frontend, services):
    services.replies[("GET", "/users/tutor-1/reviews?as=tutor")] = FakeResponse(200, {
        "reviews": [{"id": "r2", "reviewerId": "student-2", "rating": 5}, {"id": "r3", "reviewerId": "student-3", "rating": 4}],
        "summary": {"count": 2, "average": 4.5}})
    data = frontend.get("/users/tutor-1/reviews").json
    assert [r["reviewerName"] for r in data["reviews"]] == ["name-student-2", "name-student-3"]
    assert data["summary"] == {"count": 2, "average": 4.5}


def test_reviews_about_a_student(frontend, services):
    services.replies[("GET", "/users/student-2/reviews?as=student")] = FakeResponse(200, {
        "reviews": [], "summary": {"count": 0, "average": None}})
    assert frontend.get("/users/student-2/reviews?as=student").json["summary"]["count"] == 0


def test_reviews_about_needs_tutor_or_student(frontend, services):
    assert frontend.get("/users/tutor-1/reviews?as=admin").status_code == 400
    assert services.calls == []


def test_signed_out_visitors_are_sent_to_sign_in(services):
    app = create_app({"TESTING": True, "SECRET_KEY": "k", "WTF_CSRF_ENABLED": False,
                      "USERS_API_URL": "http://users.test"})
    response = app.test_client().get("/reviews/pending")
    assert response.status_code == 302 and response.headers["Location"].endswith("/login")
    assert services.calls == []


def test_reviews_say_which_the_signed_in_person_can_report(frontend, services):
    services.replies[("GET", "/users/tutor-1/reviews?as=tutor")] = FakeResponse(200, {
        "reviews": [{"id": "r1", "reviewerId": "student-1", "rating": 5}, {"id": "r2", "reviewerId": "student-2", "rating": 1},
                    {"reviewerId": "student-3", "rating": 3}],
        "summary": {"count": 3, "average": 3.0}})
    data = frontend.get("/users/tutor-1/reviews").json
    assert [r["canReport"] for r in data["reviews"]] == [False, True, False]


def test_a_review_is_reported_as_the_signed_in_person(frontend, services):
    services.replies[("POST", "/reviews/r1/report")] = FakeResponse(201, {"reported": True})
    response = frontend.post("/reviews/r1/report", json={"reason": "spam", "details": "Copied", "reporterId": "x"})
    assert response.status_code == 201
    assert services.calls == [("POST", "/reviews/r1/report", {
        "reporterId": "student-1", "reporterUsername": "student", "collegeId": "college-1",
        "reason": "spam", "details": "Copied"})]


def test_a_refused_report_says_why(frontend, services):
    services.replies[("POST", "/reviews/r1/report")] = FakeResponse(409, {"error": "You have already reported this"})
    response = frontend.post("/reviews/r1/report", json={"reason": "spam"})
    assert (response.status_code, response.json["error"]) == (409, "You have already reported this")


# Reviews on the profile (YGPT-89)

@pytest.mark.parametrize("roles, role", [(["student"], "student"), (["tutor"], "tutor")])
def test_the_profile_has_a_reviews_section_for_the_role_in_use(monkeypatch, roles, role):
    from test_account_page import _client, _sets
    user = {"id": "me-1", "username": "me", "email": "me@example.test", "roles": roles, "email_verified": True,
            "learning_preferences_completed": True, "teaching_preferences_completed": True, "preferences": _sets()}
    html = _client(monkeypatch, user).get("/account").get_data(as_text=True)
    assert '<h2 id="profile-reviews-title">Reviews</h2>' in html
    assert f'data-user-id="me-1" data-role="{role}"' in html
