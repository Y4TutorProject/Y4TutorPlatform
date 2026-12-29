from pathlib import Path
from io import BytesIO
from urllib.error import URLError

import pytest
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
    app.add_url_rule("/myrequests", endpoint="tutor_requests.my_requests", view_func=lambda: "")
    app.add_url_rule("/create_request", endpoint="tutor_requests.create_request", view_func=lambda: "")
    app.jinja_env.globals["csrf_token"] = lambda: "test-token"

    def render(requests, module_names=None):
        with app.test_request_context("/myrequests"):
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
    assert "request-id" not in html
    assert 'data-module-id="module-id"' in html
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
        def json(self):
            return [
                {"description": "Python help", "status": "Open", "budget": 25, "moduleId": "module-1"},
                {"description": "Other help", "status": "Open", "moduleId": "missing"},
            ]

    def get_requests(url, **kwargs):
        calls.append(url)
        return Response()

    monkeypatch.setattr("routes.tutor_requests.requests.get", get_requests)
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
    response = client.get("/myrequests")

    assert response.status_code == 200
    assert calls == ["http://requests.test/requests/student-1"]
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
        def json(self):
            return [{"description": "Python help", "moduleId": "module-1"}]

    monkeypatch.setattr("routes.tutor_requests.requests.get", lambda *args, **kwargs: Response())

    def fail_lookup(upstream):
        raise URLError("unavailable")

    monkeypatch.setattr("routes.sessions.open_upstream", fail_lookup)
    app = create_app({"TESTING": True, "SECRET_KEY": "test-key"})
    client = app.test_client()
    client.set_cookie("tutor_session", "test-session")

    response = client.get("/myrequests")

    assert response.status_code == 200
    assert b"Python help" in response.data
    assert b"Module name unavailable" in response.data
    assert b"Module names could not be loaded" in response.data
    assert "Request module lookup failed" in caplog.text
