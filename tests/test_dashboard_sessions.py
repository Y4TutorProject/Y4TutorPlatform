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
MODULES = [{"id": "m1", "display_name": "Databases"}, {"id": "m2", "display_name": "Networks"}]
TUTORS = {"m1": ["tutor-1"], "m2": []}


class FakeResponse:
    def __init__(self, status_code, data):
        self.status_code = status_code
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class ChatReply(FakeResponse):
    ok = True


class Services:
    """Stands in for the other services. `calls` records requests to sessions and payments."""

    def __init__(self):
        self.user, self.calls, self.replies = STUDENT, [], {}
        self.lms_down = False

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
        elif path.startswith("/students/me"):
            if self.lms_down:
                raise HTTPError(upstream.full_url, 503, "down", {}, BytesIO())
            data = ({"tutor_ids": TUTORS[path.split("/")[4]]} if path.endswith("/tutors")
                    else {"student": {}, "modules": MODULES})
        else:
            user_id = path.rsplit("/", 1)[1]
            data = {"user": {"id": user_id, "username": f"name-{user_id}"}}
        return BytesIO(json.dumps(data).encode())


@pytest.fixture
def services(monkeypatch):
    services = Services()
    services.ratings, services.ratings_asked = None, []

    def summaries(user_ids, role):
        services.ratings_asked.append((list(user_ids), role))
        return services.ratings
    monkeypatch.setattr("dashboard_svc.routes.sessions.rating_summaries", summaries)
    monkeypatch.setattr("dashboard_svc.routes.sessions.sessions_request", services.sessions)
    monkeypatch.setattr("dashboard_svc.routes.sessions.payments_request", services.payments)
    monkeypatch.setattr("dashboard_svc.routes.messaging.messaging_post", lambda client, path, payload: ChatReply(
        200, {"chats": [{"chatId": "c1", "otherUserId": "tutor-1", "timestamp": ""}]}))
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


# Where sessions appear

def test_student_dashboard_lists_sessions_after_the_tutors(frontend):
    html = frontend.get("/dashboard").get_data(as_text=True)
    assert html.index('id="tutor-results"') < html.index('id="sessions-list"')
    assert 'data-role="student"' in html
    assert 'id="request-dialog"' in html
    # The cancellation rules are shown before booking.
    assert "cancel for free within 14 days of booking" in html and "late cancellation fee" in html


def test_tutor_dashboard_is_marked_as_a_placeholder(frontend, services):
    services.user = {**TUTOR, "teaching_preferences_completed": True}
    html = frontend.get("/dashboard").get_data(as_text=True)
    assert "Placeholder for testing" in html
    assert 'data-role="tutor"' in html
    assert "request-dialog" not in html


@pytest.mark.parametrize("user, can_request", [(STUDENT, True), (TUTOR, False)])
def test_only_students_can_request_from_messages(frontend, services, user, can_request):
    services.user = user
    html = frontend.get("/messages").get_data(as_text=True)
    assert 'data-other-user-id="tutor-1"' in html
    assert ('id="chat-request-session"' in html) is can_request
    assert ('id="request-dialog"' in html) is can_request


def test_list_joins_sessions_payments_and_names(frontend, services):
    services.replies[("GET", "/users/student-1/sessions")] = FakeResponse(
        200, {"proposals": [{**PROPOSAL, "session": None}]})
    fee = {"fixedFee": 200, "early": 200, "late": 575}
    services.replies[("POST", "/payments/lookup")] = FakeResponse(
        200, {"payments": {"p1": {"status": "held"}}, "cancellationFees": {str(PROPOSAL["price"]): fee}})
    [item] = frontend.get("/sessions/mine").json["sessions"]
    assert (item["role"], item["displayName"], item["payment"]) == ("student", "name-tutor-1", {"status": "held"})
    assert item["cancellationFee"] == fee
    assert services.calls[-1][2]["prices"] == [PROPOSAL["price"]]


def test_empty_list_does_not_ask_payments(frontend, services):
    services.replies[("GET", "/users/student-1/sessions")] = FakeResponse(200, {"proposals": []})
    assert frontend.get("/sessions/mine").json == {"sessions": []}
    assert len(services.calls) == 1


# Requests

REQUEST = {"tutorId": "tutor-1", "moduleId": "m1",
           "startTime": PROPOSAL["startTime"], "endTime": PROPOSAL["endTime"]}


def test_student_requests_a_session(frontend, services):
    services.replies[("POST", "/proposals")] = FakeResponse(201, PROPOSAL)
    response = frontend.post("/proposals", json={**REQUEST, "studentId": "someone-else", "moduleName": "Fake", "price": 1})
    assert response.status_code == 201
    assert services.calls == [("POST", "/proposals", {**REQUEST, "studentId": "student-1", "moduleName": "Databases"})]


@pytest.mark.parametrize("changes", [
    {"tutorId": "not-a-tutor"}, {"tutorId": None}, {"moduleId": "m2"}, {"moduleId": "not-mine"}, {"moduleId": ["m1"]},
])
def test_request_is_limited_to_tutors_of_their_modules(frontend, services, changes):
    assert frontend.post("/proposals", json={**REQUEST, **changes}).status_code == 400
    assert services.calls == []


def test_modules_shared_with_a_tutor(frontend, services):
    assert frontend.get("/sessions/tutors/tutor-1/modules").json == {"modules": [{"id": "m1", "name": "Databases"}]}
    assert frontend.get("/sessions/tutors/other/modules").json == {"modules": []}
    services.lms_down = True
    assert frontend.get("/sessions/tutors/tutor-1/modules").status_code == 502
    assert frontend.post("/proposals", json=REQUEST).status_code == 502


def test_tutor_accepts_at_a_price(frontend, services):
    services.user = TUTOR
    frontend.post("/proposals/p1/accept", json={"price": 2000, "userId": "someone-else"})
    assert services.calls == [("POST", "/proposals/p1/accept", {"userId": "tutor-1", "price": 2000})]


def test_student_pays_the_saved_price(frontend, services):
    services.user = {**STUDENT, "college_id": "college-1"}
    services.replies[("GET", "/proposals/p1")] = FakeResponse(200, PROPOSAL)
    services.replies[("POST", "/checkouts")] = FakeResponse(200, {"url": "https://pay.test"})
    assert frontend.post("/proposals/p1/pay", json={"price": 1}).json == {"url": "https://pay.test"}
    assert services.calls[-1] == ("POST", "/checkouts", {"proposal": PROPOSAL, "collegeId": "college-1"})


@pytest.mark.parametrize("changes, status", [({"studentId": "someone-else"}, 403), ({"status": "withdrawn"}, 409)])
def test_only_the_student_can_pay_for_an_open_offer(frontend, services, changes, status):
    services.replies[("GET", "/proposals/p1")] = FakeResponse(200, {**PROPOSAL, **changes})
    assert frontend.post("/proposals/p1/pay").status_code == status
    assert len(services.calls) == 1


@pytest.mark.parametrize("path", ["/proposals/p1/close", "/sessions/p1/cancel", "/sessions/p1/continue"])
def test_changes_are_made_as_the_signed_in_user(frontend, services, path):
    services.replies[("POST", path)] = FakeResponse(409, {"error": "Too late"})
    response = frontend.post(path, json={"userId": "someone-else"})
    assert (response.status_code, response.json) == (409, {"error": "Too late"})
    assert services.calls == [("POST", path, {"userId": "student-1"})]


def test_rescheduling_is_asked_and_answered_as_the_signed_in_user(frontend, services):
    times = {"startTime": "2999-01-01T10:00:00+00:00", "endTime": "2999-01-01T11:00:00+00:00"}
    for path in ("/sessions/p1/reschedule", "/sessions/p1/reschedule/answer"):
        services.replies[("POST", path)] = FakeResponse(200, {"id": "p1"})
    assert frontend.post("/sessions/p1/reschedule", json={**times, "userId": "someone-else"}).status_code == 200
    assert frontend.post("/sessions/p1/reschedule/answer", json={"accept": True, "userId": "x"}).status_code == 200
    assert services.calls == [
        ("POST", "/sessions/p1/reschedule", {"userId": "student-1", **times, "insteadOfCancelling": False, "price": None}),
        ("POST", "/sessions/p1/reschedule/answer", {"userId": "student-1", "accept": True, "price": None})]


def session_reply(services, **changes):
    services.replies[("GET", "/sessions/p1")] = FakeResponse(200, {
        "id": "p1", "studentId": "student-1", "tutorId": "tutor-1", "status": "booked", "price": 2500,
        "reschedule": {"at": "2026-12-27T10:00:00+00:00", "tutorAccepted": True, "price": 3000}, **changes})


def test_a_student_pays_a_higher_price_for_a_new_time(frontend, services):
    session_reply(services)
    services.replies[("POST", "/reschedule-checkouts")] = FakeResponse(200, {"url": "https://pay.test/1"})
    assert frontend.post("/sessions/p1/reschedule/pay").json == {"url": "https://pay.test/1"}
    assert services.calls[-1] == ("POST", "/reschedule-checkouts", {
        "sessionId": "p1", "studentId": "student-1", "at": "2026-12-27T10:00:00+00:00", "price": 3000})


@pytest.mark.parametrize("changes, status", [
    ({"studentId": "someone-else"}, 403),
    ({"reschedule": {"at": "x", "tutorAccepted": True, "price": 2000}}, 409),  # lower, so nothing to pay
    ({"reschedule": {"at": "x", "tutorAccepted": False, "price": None}}, 409),
])
def test_only_the_student_pays_a_higher_price_the_tutor_set(frontend, services, changes, status):
    session_reply(services, **changes)
    assert frontend.post("/sessions/p1/reschedule/pay").status_code == status


def test_the_tutor_lets_a_late_cancellation_go(frontend, services):
    services.user = TUTOR
    assert frontend.post("/sessions/p1/refund", json={"accept": False}).status_code == 400
    services.replies[("POST", "/refund-reviews")] = FakeResponse(200, {"status": "fee_refund_pending"})
    assert frontend.post("/sessions/p1/refund", json={"accept": True}).status_code == 200
    assert services.calls == [("POST", "/refund-reviews", {"sessionId": "p1", "tutorId": "tutor-1", "accept": True})]


def test_student_tips_after_a_completed_session(frontend, services):
    session = {"id": "p1", "tutorId": "tutor-1", "studentId": "student-1", "status": "completed"}
    services.replies[("GET", "/sessions/p1")] = FakeResponse(200, session)
    services.replies[("POST", "/tips")] = FakeResponse(200, {"url": "https://pay.test/tip"})
    assert frontend.post("/sessions/p1/tip", json={"amount": 500, "studentId": "someone-else"}).json == {"url": "https://pay.test/tip"}
    assert services.calls[-1] == ("POST", "/tips", {"sessionId": "p1", "studentId": "student-1", "amount": 500})


@pytest.mark.parametrize("changes, status", [({"studentId": "someone-else"}, 403), ({"status": "booked"}, 409)])
def test_only_the_student_tips_a_completed_session(frontend, services, changes, status):
    services.replies[("GET", "/sessions/p1")] = FakeResponse(200, {
        "id": "p1", "tutorId": "tutor-1", "studentId": "student-1", "status": "completed", **changes})
    assert frontend.post("/sessions/p1/tip", json={"amount": 500}).status_code == status
    assert len(services.calls) == 1


def test_service_down_is_502(frontend, services):
    services.replies[("POST", "/sessions/p1/cancel")] = requests.ConnectionError("down")
    assert frontend.post("/sessions/p1/cancel").status_code == 502


def test_changes_need_a_csrf_token(frontend):
    frontend.application.config["WTF_CSRF_ENABLED"] = True
    assert frontend.post("/proposals/p1/pay").status_code == 400


@pytest.mark.parametrize("dev_mode", [True, False])
def test_test_buttons_need_development_mode(frontend, dev_mode):
    frontend.application.config["DEV_MODE"] = dev_mode
    assert ("data-test-buttons" in frontend.get("/dashboard").get_data(as_text=True)) is dev_mode


def test_test_buttons_act_as_the_signed_in_user(frontend, services):
    frontend.post("/sessions/p1/test-complete", json={"userId": "someone-else"})
    frontend.post("/sessions/p1/test-skip-dispute", json={"userId": "someone-else"})
    assert services.calls == [
        ("POST", "/test/sessions/p1/complete", {"userId": "student-1"}),
        ("POST", "/test/skip-dispute-period", {"sessionId": "p1", "userId": "student-1"})]


# Payouts

PAYOUT_ROUTES = [("get", "/payouts/mine"), ("post", "/payouts/setup"), ("post", "/payouts"), ("post", "/payouts/test-automatic")]


@pytest.mark.parametrize("method, path", PAYOUT_ROUTES)
def test_payouts_are_only_for_tutors(frontend, services, method, path):
    assert getattr(frontend, method)(path, **({"json": {}} if method == "post" else {})).status_code == 403
    assert services.calls == []


def test_tutors_use_their_own_payouts(frontend, services, monkeypatch):
    monkeypatch.setattr("dashboard_svc.routes.payouts.payments_request", services.payments)
    services.user = {**TUTOR, "email": "tutor@example.com"}
    frontend.get("/payouts/mine")
    frontend.post("/payouts/setup", json={"tutorId": "someone-else"})
    frontend.post("/payouts", json={"tutorId": "someone-else", "amount": 2000})
    frontend.post("/payouts/test-automatic", json={})
    assert services.calls == [
        ("POST", "/payouts/summary", {"tutorId": "tutor-1"}),
        ("POST", "/payouts/account-link", {"tutorId": "tutor-1", "name": "tutor", "email": "tutor@example.com"}),
        ("POST", "/payouts", {"tutorId": "tutor-1", "amount": 2000}),
        ("POST", "/test/automatic-payout", {"tutorId": "tutor-1"})]


@pytest.mark.parametrize("user, shown", [(STUDENT, False), ({**TUTOR, "teaching_preferences_completed": True}, True)])
def test_only_the_tutor_dashboard_has_payouts(frontend, services, user, shown):
    services.user = user
    assert ('id="payouts"' in frontend.get("/dashboard").get_data(as_text=True)) is shown


def test_tutors_see_each_students_rating_from_other_tutors(frontend, services):
    services.replies[("GET", "/users/student-1/sessions")] = FakeResponse(200, {"proposals": [
        {**PROPOSAL, "session": None},
        {**PROPOSAL, "id": "p2", "studentId": "student-2", "session": None},
        {**PROPOSAL, "id": "p3", "tutorId": "tutor-9", "studentId": "student-1", "session": None}]})
    services.replies[("POST", "/payments/lookup")] = FakeResponse(200, {"payments": {}})
    services.user = {**STUDENT, "id": "tutor-1"}
    services.replies[("GET", "/users/tutor-1/sessions")] = services.replies[("GET", "/users/student-1/sessions")]
    services.ratings = {"student-1": {"count": 2, "average": 4.5}}
    items = {item["id"]: item for item in frontend.get("/sessions/mine").json["sessions"]}
    assert items["p1"]["otherRating"] == {"count": 2, "average": 4.5}
    assert items["p2"]["otherRating"] == {"count": 0, "average": None}
    assert "otherRating" not in items["p3"]  # the signed-in person is the student here
    assert services.ratings_asked == [(["student-1", "student-2"], "student")]


def test_sessions_show_without_ratings_when_reviews_is_down(frontend, services):
    services.user = {**STUDENT, "id": "tutor-1"}
    services.replies[("GET", "/users/tutor-1/sessions")] = FakeResponse(200, {"proposals": [{**PROPOSAL, "session": None}]})
    services.replies[("POST", "/payments/lookup")] = FakeResponse(200, {"payments": {}})
    [item] = frontend.get("/sessions/mine").json["sessions"]
    assert item["role"] == "tutor" and "otherRating" not in item