import json
from io import BytesIO
from urllib.error import HTTPError

import pytest
import requests

from dashboard_svc.app import create_app

STUDENT = {"id": "student-1", "username": "student", "roles": ["student"], "email_verified": True}
TUTOR = {"id": "tutor-1", "username": "tutor", "roles": ["tutor", "student"], "email_verified": True}
PROPOSAL = {"id": "p1", "tutorId": "tutor-1", "studentId": "student-1", "moduleId": "m1", "moduleName": "Databases",
            "startTime": "2999-12-01T10:00:00+00:00", "endTime": "2999-12-01T11:00:00+00:00",
            "price": 2500, "status": "open"}
MODULES = [{"id": "m1", "display_name": "Databases", "roles": ["student", "tutor"]},
           {"id": "m2", "display_name": "Networks", "roles": ["student"]}]


class FakeResponse:
    def __init__(self, status_code, data):
        self.status_code = status_code
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class Services:
    """Stands in for the other services. `calls` records requests to sessions and payments."""

    def __init__(self):
        self.user, self.calls, self.replies = STUDENT, [], {}
        self.chats, self.lms_down = [{"otherUserId": "student-1"}], False

    def sessions(self, method, path, payload=None):
        return self._answer(method, path, payload)

    def payments(self, path, payload):
        return self._answer("POST", path, payload)

    def _answer(self, method, path, payload):
        self.calls.append((method, path, payload))
        reply = self.replies.get((method, path), FakeResponse(200, {"ok": True}))
        if isinstance(reply, Exception):
            raise reply
        return reply

    def open(self, upstream, timeout):
        path = upstream.full_url.split(".test", 1)[1]
        if path == "/users/me":
            data = {"user": self.user}
        elif path == "/students/me/modules":
            if self.lms_down:
                raise HTTPError(upstream.full_url, 503, "down", {}, BytesIO())
            data = {"modules": MODULES}
        else:
            user_id = path.rsplit("/", 1)[1]
            data = {"user": {"id": user_id, "username": f"name-{user_id}"}}
        return BytesIO(json.dumps(data).encode())


@pytest.fixture
def services(monkeypatch):
    services = Services()
    monkeypatch.setattr("routes.sessions.sessions_request", services.sessions)
    monkeypatch.setattr("routes.sessions.payments_request", services.payments)
    monkeypatch.setattr("routes.sessions.messaging_post",
                        lambda client, path, payload: FakeResponse(200, {"chats": [dict(chat) for chat in services.chats]}))
    return services


@pytest.fixture
def frontend(monkeypatch, services):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "WTF_CSRF_ENABLED": False,
        "USERS_API_URL": "http://users.test",
        "LMS_API_URL": "http://lms.test",
        "DASHBOARD_SHARED_SECRET": "secret",
    })
    monkeypatch.setattr(app.extensions["users_opener"], "open", services.open)
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")
    return client


# Page

def test_tutor_chooses_from_their_chats_and_modules(frontend, services):
    services.user = TUTOR
    html = frontend.get("/sessions").get_data(as_text=True)
    assert '<option value="student-1">name-student-1</option>' in html
    assert '<option value="m1">Databases</option>' in html
    assert "Networks" not in html


def test_student_has_no_offer_form(frontend):
    html = frontend.get("/sessions").get_data(as_text=True)
    assert 'id="sessions-list"' in html
    assert "offer-form" not in html


@pytest.mark.parametrize("problem, message", [
    ({"lms_down": True}, "could not be loaded"),
    ({"chats": []}, "once you have a chat with them"),
])
def test_page_still_opens_without_choices(frontend, services, problem, message):
    services.user = TUTOR
    vars(services).update(problem)
    response = frontend.get("/sessions")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert message in html
    assert "offer-form" not in html


def test_people_who_are_not_students_or_tutors_are_sent_away(frontend, services):
    services.user = {**STUDENT, "roles": ["college_admin"]}
    assert frontend.get("/sessions").headers["Location"] == "/dashboard"


def test_list_joins_sessions_payments_and_names(frontend, services):
    services.replies[("GET", "/users/student-1/sessions")] = FakeResponse(
        200, {"proposals": [{**PROPOSAL, "session": None}]})
    services.replies[("POST", "/payments/lookup")] = FakeResponse(200, {"payments": {"p1": {"status": "held"}}})
    [item] = frontend.get("/sessions/mine").json["sessions"]
    assert (item["role"], item["displayName"], item["payment"]) == ("student", "name-tutor-1", {"status": "held"})


def test_empty_list_does_not_ask_payments(frontend, services):
    services.replies[("GET", "/users/student-1/sessions")] = FakeResponse(200, {"proposals": []})
    assert frontend.get("/sessions/mine").json == {"sessions": []}
    assert len(services.calls) == 1


# Offers

OFFER = {"studentId": "student-1", "moduleId": "m1", "price": 2500,
         "startTime": PROPOSAL["startTime"], "endTime": PROPOSAL["endTime"]}


def test_tutor_offers_a_session(frontend, services):
    services.user = TUTOR
    services.replies[("POST", "/proposals")] = FakeResponse(201, PROPOSAL)
    assert frontend.post("/proposals", json={**OFFER, "tutorId": "someone-else"}).status_code == 201
    assert services.calls == [("POST", "/proposals", {**OFFER, "tutorId": "tutor-1", "moduleName": "Databases"})]


@pytest.mark.parametrize("changes", [
    {"studentId": "stranger"}, {"studentId": ["student-1"]}, {"moduleId": "m2"}, {"moduleId": None},
])
def test_offer_is_limited_to_their_chats_and_modules(frontend, services, changes):
    services.user = TUTOR
    assert frontend.post("/proposals", json={**OFFER, **changes}).status_code == 400
    assert services.calls == []


def test_student_cannot_offer_a_session(frontend, services):
    services.lms_down = True
    assert frontend.post("/proposals", json=OFFER).status_code == 502
    assert services.calls == []


def test_student_pays_the_saved_price(frontend, services):
    services.replies[("GET", "/proposals/p1")] = FakeResponse(200, PROPOSAL)
    services.replies[("POST", "/checkouts")] = FakeResponse(200, {"url": "https://pay.test"})
    assert frontend.post("/proposals/p1/pay", json={"price": 1}).json == {"url": "https://pay.test"}
    assert services.calls[-1] == ("POST", "/checkouts", {"proposal": PROPOSAL})


@pytest.mark.parametrize("changes, status", [({"studentId": "someone-else"}, 403), ({"status": "withdrawn"}, 409)])
def test_only_the_student_can_pay_for_an_open_offer(frontend, services, changes, status):
    services.replies[("GET", "/proposals/p1")] = FakeResponse(200, {**PROPOSAL, **changes})
    assert frontend.post("/proposals/p1/pay").status_code == status
    assert len(services.calls) == 1


@pytest.mark.parametrize("path", ["/proposals/p1/close", "/sessions/p1/cancel"])
def test_changes_are_made_as_the_signed_in_user(frontend, services, path):
    services.replies[("POST", path)] = FakeResponse(409, {"error": "Too late"})
    response = frontend.post(path, json={"userId": "someone-else"})
    assert (response.status_code, response.json) == (409, {"error": "Too late"})
    assert services.calls == [("POST", path, {"userId": "student-1"})]


def test_tutor_answers_a_refund(frontend, services):
    services.user = TUTOR
    assert frontend.post("/sessions/p1/refund", json={"accept": "no"}).status_code == 400
    assert frontend.post("/sessions/p1/refund", json={"accept": False}).status_code == 200
    assert services.calls == [("POST", "/refund-reviews", {"sessionId": "p1", "tutorId": "tutor-1", "accept": False})]


def test_service_down_is_502(frontend, services):
    services.replies[("POST", "/sessions/p1/cancel")] = requests.ConnectionError("down")
    assert frontend.post("/sessions/p1/cancel").status_code == 502


def test_changes_need_a_csrf_token(frontend):
    frontend.application.config["WTF_CSRF_ENABLED"] = True
    assert frontend.post("/proposals/p1/pay").status_code == 400
