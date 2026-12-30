from pathlib import Path
from io import BytesIO
from urllib.error import URLError

import pytest
import requests
from flask import Flask, render_template
from jinja2 import ChoiceLoader, FileSystemLoader


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def render_requests():
    app = Flask(__name__, template_folder=str(ROOT / "dashboard_svc" / "templates"))
    app.jinja_loader = ChoiceLoader([
        app.jinja_loader,
        FileSystemLoader(ROOT / "frontend_shared" / "templates"),
    ])
    app.add_url_rule("/requests/myrequests", endpoint="tutor_requests.my_requests", view_func=lambda: "")
    app.add_url_rule("/requests/create_request", endpoint="tutor_requests.create_request", view_func=lambda: "")
    app.add_url_rule("/requests/update_request", endpoint="tutor_requests.update_request", view_func=lambda: "")
    app.add_url_rule("/requests/delete_request", endpoint="tutor_requests.delete_request", view_func=lambda: "")
    app.add_url_rule("/requests/<request_id>/proposals", endpoint="tutor_requests.request_proposals", view_func=lambda request_id: "")
    app.jinja_env.globals["csrf_token"] = lambda: "test-token"

    def render(requests, module_names=None):
        with app.test_request_context("/requests/myrequests"):
            return render_template(
                "request-proposal/myrequests.html",
                requests=requests,
                module_names=module_names or {},
                active_role="student",
            )

    return render


def test_request_cards_show_relevant_details(render_requests):
    html = render_requests([{
        "description": "Help with Python <programming>",
        "status": "Open",
        "preferredTime": "2027-01-15T14:00:00",
        "location": "Library",
        "budget": 25.0,
        "id": "request-id",
        "moduleId": "module-id",
        "acceptedProposalId": "proposal-id",
    }], {"module-id": "Computer Science"})

    assert '<h2 class="h5 mb-0">Computer Science</h2>' in html
    assert "Request 1" not in html
    assert "Help with Python &lt;programming&gt;" in html
    assert "Open" in html
    assert "2027-01-15 14:00:00" in html
    assert "Library" in html
    assert "&#8364;25.00" in html
    assert 'data-id="request-id"' in html
    assert 'data-request-id="request-id"' in html
    assert 'data-delete-url="/requests/delete_request"' in html
    assert 'data-module-id="module-id"' in html
    assert 'data-url="/requests/request-id/proposals"' in html
    assert 'id="request-proposals"' in html
    assert "proposal-id" not in html


def test_request_cards_handle_missing_optional_details_and_zero_budget(render_requests):
    html = render_requests([{"description": "Help", "budget": 0}])

    assert "Status unavailable" in html
    assert "Module name unavailable" in html
    assert html.count("Not specified") == 2
    assert "&#8364;0.00" in html


def test_empty_requests_shows_empty_state(render_requests):
    html = render_requests([])
    assert "You haven&#39;t made any tutoring requests yet." in html or (
        "You haven't made any tutoring requests yet." in html
    )


def test_requests_page_uses_app_config_and_renders_requests(monkeypatch):
    from dashboard_svc.app import create_app

    monkeypatch.setattr("users_client.authenticated_user", lambda: {
        "id": "student-1", "roles": ["student"], "email_verified": True,
    })
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [
                {"description": "Python help", "status": "Open", "budget": 25, "moduleId": "module-1"},
                {"description": "Other help", "status": "Open", "moduleId": "missing"},
            ]

    def get_requests(method, path, *args):
        calls.append(path)
        return Response()

    monkeypatch.setattr("routes.tutor_requests.student_requests_request", get_requests)
    lms_calls = []

    def open_lms(upstream):
        lms_calls.append(upstream.full_url)
        return BytesIO(b'{"modules":[{"id":"module-1","display_name":"Computer Science"}]}')

    monkeypatch.setattr("routes.sessions.open_upstream", open_lms)
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-key",
        "STUDENT_REQUEST_API_URL": "http://requests.test/",
    })
    client = app.test_client()
    client.set_cookie("tutor_session", "test-session")
    response = client.get("/requests/myrequests")

    assert response.status_code == 200
    assert calls == ["/requests/student-1"]
    assert lms_calls == ["http://gateway/api/lms/students/me"]
    assert b"Python help" in response.data
    assert b"Computer Science" in response.data
    assert b"Module name unavailable" in response.data


def test_requests_remain_visible_when_module_lookup_fails(monkeypatch, caplog):
    from dashboard_svc.app import create_app

    monkeypatch.setattr("users_client.authenticated_user", lambda: {
        "id": "student-1", "roles": ["student"], "email_verified": True,
    })

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"description": "Python help", "moduleId": "module-1"}]

    monkeypatch.setattr("routes.tutor_requests.student_requests_request", lambda *args, **kwargs: Response())

    def fail_lookup(upstream):
        raise URLError("unavailable")

    monkeypatch.setattr("routes.sessions.open_upstream", fail_lookup)
    app = create_app({"TESTING": True, "SECRET_KEY": "test-key"})
    client = app.test_client()
    client.set_cookie("tutor_session", "test-session")

    response = client.get("/requests/myrequests")

    assert response.status_code == 200
    assert b"Python help" in response.data
    assert b"Module name unavailable" in response.data
    assert b"Module names could not be loaded" in response.data
    assert "Request module lookup failed" in caplog.text


FORM = {
    "moduleId": "module-1", "description": "Python help", "preferredTime": "2027-01-15T14:00",
    "location": "Library", "budget": "25",
    # Fields the form does not own must be ignored.
    "studentId": "someone-else", "status": "Accepted",
}


@pytest.fixture
def signed_in(monkeypatch):
    from dashboard_svc.app import create_app

    monkeypatch.setattr("users_client.authenticated_user", lambda: {
        "id": "student-1", "college_id": "college-1", "username": "sam",
        "roles": ["student"], "email_verified": True,
    })
    app = create_app({"TESTING": True, "SECRET_KEY": "test-key", "WTF_CSRF_ENABLED": False,
                      "STUDENT_REQUEST_API_URL": "http://requests.test"})
    client = app.test_client()
    client.set_cookie("tutor_session", "test-session")
    return client


def test_requests_page_reports_service_unavailable(signed_in, monkeypatch, caplog):
    def fail_lookup(*args):
        raise requests.ConnectionError("unavailable")

    monkeypatch.setattr("routes.tutor_requests.student_requests_request", fail_lookup)
    assert signed_in.get("/requests/myrequests").status_code == 503
    assert "Student request lookup failed" in caplog.text


class ServiceResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.body = body

    def json(self):
        return self.body

    def raise_for_status(self):
        pass


def test_request_proposals_are_proxied_for_student(signed_in, monkeypatch):
    calls = []

    def service(method, path):
        calls.append((method, path))
        return ServiceResponse(200, [{"id": "proposal-1", "tutorId": "tutor-1"}])

    monkeypatch.setattr("routes.tutor_requests.student_requests_request", service)
    response = signed_in.get("/requests/request-1/proposals")
    assert response.status_code == 200
    assert response.json == [{"id": "proposal-1", "tutorId": "tutor-1"}]
    assert calls == [("GET", "/proposals/request-1")]


def test_request_proposals_do_not_expose_another_students_request(signed_in, monkeypatch):
    monkeypatch.setattr(
        "routes.tutor_requests.student_requests_request",
        lambda *args: ServiceResponse(404, {}),
    )
    assert signed_in.get("/requests/other/proposals").status_code == 404


def test_create_request_saves_and_notifies_despite_notification_failure(signed_in, monkeypatch):
    sent, notified = [], []

    def post(method, path, payload):
        sent.append((path, payload))
        return ServiceResponse(201, {"id": "new-id"})

    def notify(**kwargs):
        notified.append(kwargs)
        raise URLError("unavailable")

    monkeypatch.setattr("routes.tutor_requests.student_requests_request", post)
    monkeypatch.setattr("routes.tutor_requests.send_create_request_notification", notify)

    response = signed_in.post("/requests/create_request", data=FORM)

    assert response.status_code == 302
    assert sent == [("/requests", {
        "moduleId": "module-1", "description": "Python help", "preferredTime": "2027-01-15T14:00",
        "location": "Library", "budget": 25.0, "studentId": "student-1", "collegeId": "college-1",
    })]
    assert notified == [{"request_id": "new-id", "module_id": "module-1",
                         "actor_id": "student-1", "student_name": "sam"}]


@pytest.mark.parametrize("request_id, status, updated", [("mine", 302, 1), ("not-mine", 404, 0)])
def test_update_request_is_limited_to_own_requests(signed_in, monkeypatch, request_id, status, updated):
    sent = []

    def call(method, path, payload=None):
        if method == "GET":
            return ServiceResponse(200, [{"id": "mine"}])
        sent.append(path)
        return ServiceResponse(200, {})

    monkeypatch.setattr("routes.tutor_requests.student_requests_request", call)

    response = signed_in.post("/requests/update_request", data={**FORM, "id": request_id})

    assert response.status_code == status
    assert sent == ["/requests/mine"] * updated


@pytest.mark.parametrize("eligible, status", [(True, 200), (False, 403)])
def test_tutor_request_read_requires_lms_membership(monkeypatch, eligible, status):
    from dashboard_svc.app import create_app

    monkeypatch.setattr("users_client.authenticated_user", lambda: {
        "id": "tutor-1", "college_id": "college-1",
        "roles": ["tutor"], "email_verified": True,
    })
    monkeypatch.setattr(
        "routes.tutor_requests.module_tutor_ids",
        lambda module: ["tutor-1"] if eligible else [],
    )
    calls = []

    def service(method, path, **kwargs):
        calls.append((method, path, kwargs))
        return ServiceResponse(200, [{"id": "request-1"}])

    monkeypatch.setattr("routes.tutor_requests.student_requests_request", service)
    app = create_app({"TESTING": True, "SECRET_KEY": "test-key"})
    client = app.test_client()
    client.set_cookie("tutor_session", "test-session")
    response = client.get("/requests/student-requests/student-1?module_id=module-1")

    assert response.status_code == status
    assert calls == ([("GET", "/requests/student-1", {"tutor_modules": ["module-1"]})]
                     if eligible else [])
