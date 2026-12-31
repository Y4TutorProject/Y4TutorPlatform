import json
import re
from io import BytesIO

import pytest

from dashboard_svc.app import create_app


@pytest.fixture
def frontend(monkeypatch):
    app = create_app({"TESTING": True, "USERS_API_URL": "http://users.test"})
    client = app.test_client()
    client.set_cookie("tutor_session", "signed-session")

    def serve(user):
        monkeypatch.setattr(
            app.extensions["users_opener"], "open",
            lambda *args, **kwargs: BytesIO(json.dumps({"user": {
                "email_verified": True, "username": "someone", **user,
            }}).encode()))
    return client, serve


def test_learning_is_the_default_preference_page(frontend):
    client, serve = frontend
    serve({"roles": ["student"], "preferences_completed": True,
           "preferences": {"visual": 9}, "teaching_preferences": {"visual": 3}})
    html = client.get("/preferences").get_data(as_text=True)
    assert 'data-kind="learning"' in html
    assert 'value="9"' in html and 'value="3"' not in html
    assert "Edit your learning preferences" in html


def test_teaching_page_uses_teaching_scores(frontend):
    client, serve = frontend
    serve({"roles": ["tutor"], "teaching_preferences_completed": True,
           "preferences": {"visual": 9}, "teaching_preferences": {"visual": 3}})
    response = client.get("/preferences?type=teaching")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'data-kind="teaching"' in html and 'data-onboarding="false"' in html
    assert 'action="/preferences?type=teaching" method="post"' in html
    assert 'name="csrf_token"' in html
    assert 'value="3"' in html and 'value="9"' not in html
    assert "Teaching with pictures" in html


def test_preference_page_marks_availability_and_location_for_requested_kind(frontend):
    client, serve = frontend
    serve({"roles": ["student"], "preferences": {
        "learning": {
            "styles": {}, "availability": "evening", "location": "in_person", "budget": 10,
        },
        "teaching": {
            "styles": {}, "availability": "morning", "location": "online", "budget": 20,
        },
    }})

    learning = client.get("/preferences?type=learning").get_data(as_text=True)
    assert re.search(r'name="availability"[^>]*value="evening"[^>]*checked', learning)
    assert not re.search(r'name="availability"[^>]*value="morning"[^>]*checked', learning)
    assert re.search(r'name="location"[^>]*value="in_person"[^>]*checked', learning)
    assert not re.search(r'name="location"[^>]*value="online"[^>]*checked', learning)
    assert re.search(r'name="budget"[^>]*value="10"[^>]*checked', learning)

    teaching = client.get("/preferences?type=teaching").get_data(as_text=True)
    assert re.search(r'name="availability"[^>]*value="morning"[^>]*checked', teaching)
    assert not re.search(r'name="availability"[^>]*value="evening"[^>]*checked', teaching)
    assert re.search(r'name="location"[^>]*value="online"[^>]*checked', teaching)
    assert not re.search(r'name="location"[^>]*value="in_person"[^>]*checked', teaching)
    assert re.search(r'name="budget"[^>]*value="20"[^>]*checked', teaching)


def test_preference_page_offers_and_preselects_flexible(frontend):
    client, serve = frontend
    serve({"roles": ["student"], "preferences": {"learning": {
        "styles": {}, "availability": "flexible", "location": "flexible",
    }}})
    html = client.get("/preferences").get_data(as_text=True)
    assert re.search(r'name="availability"[^>]*value="flexible"[^>]*checked', html)
    assert re.search(r'name="location"[^>]*value="flexible"[^>]*checked', html)


@pytest.mark.parametrize("kind", ["learning", "teaching"])
def test_preference_ratings_are_sliders_with_current_values(frontend, kind):
    client, serve = frontend
    serve({"roles": ["tutor"], "preferences": {"visual": 9},
           "teaching_preferences": {"visual": 3}})
    html = client.get(f"/preferences?type={kind}").get_data(as_text=True)
    expected = 9 if kind == "learning" else 3
    for key in ("visual", "auditory", "reading_writing", "kinesthetic"):
        slider = re.search(rf'<input id="preference-{key}"[^>]+>', html).group()
        assert f'name="{key}"' in slider
        assert 'type="range"' in slider
        assert 'min="0"' in slider and 'max="10"' in slider and 'step="1"' in slider
        score = expected if key == "visual" else 0
        assert f'value="{score}"' in slider
        assert f'<span id="value-{key}">{score}</span>' in html


@pytest.mark.parametrize("completed,expected", [(False, "true"), (True, "false")])
def test_learning_onboarding_follows_completion(frontend, completed, expected):
    client, serve = frontend
    serve({"roles": ["student"], "preferences_completed": completed})
    assert f'data-onboarding="{expected}"' in client.get("/preferences").get_data(as_text=True)


@pytest.mark.parametrize("completed,expected", [(False, "true"), (True, "false")])
def test_teaching_onboarding_follows_completion_for_tutors(frontend, completed, expected):
    client, serve = frontend
    serve({"roles": ["tutor"], "teaching_preferences_completed": completed})
    html = client.get("/preferences?type=teaching").get_data(as_text=True)
    assert f'data-onboarding="{expected}"' in html


def test_teaching_page_does_not_onboard_non_tutors(frontend):
    client, serve = frontend
    serve({"roles": ["student"], "teaching_preferences_completed": False})
    assert 'data-onboarding="false"' in client.get("/preferences?type=teaching").get_data(as_text=True)


def test_unknown_preference_type_is_not_found(frontend):
    client, serve = frontend
    serve({"roles": ["student"]})
    assert client.get("/preferences?type=other").status_code == 404


def test_native_preference_form_proxies_json_with_users_csrf(frontend, monkeypatch):
    client, serve = frontend
    serve({"id": "student-id", "roles": ["student"], "preferences_completed": False})
    client.application.config["SECRET_KEY"] = "dashboard-test-secret"
    html = client.get("/preferences").get_data(as_text=True)
    csrf_token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    upstream_calls = []
    mutation_paths = []

    class JSONResponse(BytesIO):
        status = 200

    def open_upstream(upstream, timeout):
        upstream_calls.append(upstream)
        if upstream.full_url.endswith("/users/me"):
            return JSONResponse(json.dumps({"user": {
                "id": "student-id", "roles": ["student"], "email_verified": True,
                "learning_preferences_completed": False,
            }}).encode())
        if upstream.full_url.endswith("/auth/csrf"):
            return JSONResponse(b'{"csrf_token": "users-csrf-token"}')
        assert upstream.method == "PUT"
        assert upstream.headers["X-csrftoken"] == "users-csrf-token"
        assert upstream.headers["Content-type"] == "application/json"
        payloads = {
            "/users/me/preferences/styles/learning": {"preferences": {
                "visual": 5, "auditory": 2, "reading_writing": 7, "kinesthetic": 1,
            }},
            "/users/me/preferences/availability/learning": {"availability": "evening"},
            "/users/me/preferences/location/learning": {"location": "in_person"},
            "/users/me/preferences/budget/learning": {"budget": 15},
        }
        assert upstream.full_url.endswith(tuple(payloads))
        mutation_paths.append(upstream.full_url)
        assert json.loads(upstream.data) == next(
            payload for path, payload in payloads.items()
            if upstream.full_url.endswith(path)
        )
        return JSONResponse(json.dumps({"user": {"id": "student-id"}}).encode())

    monkeypatch.setattr(client.application.extensions["users_opener"], "open", open_upstream)
    response = client.post(
        "/preferences?type=learning",
        data={
            "csrf_token": csrf_token,
            "visual": "5",
            "auditory": "2",
            "reading_writing": "7",
            "kinesthetic": "1",
            "availability": "evening",
            "location": "in_person",
            "budget": "15",
        },
    )

    assert response.status_code == 302
    assert response.location == "/dashboard"
    assert len(upstream_calls) == 9
    assert mutation_paths == [
        "http://users.test/users/me/preferences/styles/learning",
        "http://users.test/users/me/preferences/availability/learning",
        "http://users.test/users/me/preferences/location/learning",
        "http://users.test/users/me/preferences/budget/learning",
    ]


def test_preference_form_updates_only_changed_availability(frontend, monkeypatch):
    client, serve = frontend
    user = {
        "id": "student-id",
        "roles": ["student"],
        "learning_preferences_completed": True,
        "preferences": {
            "learning": {
                "styles": {
                    "visual": 5, "auditory": 2, "reading_writing": 7, "kinesthetic": 1,
                },
                "availability": "morning",
                "location": "online",
                "budget": 15,
            },
            "teaching": {
                "styles": {}, "availability": "morning", "location": "online",
            },
        },
    }
    serve(user)
    client.application.config["SECRET_KEY"] = "dashboard-test-secret"
    html = client.get("/preferences").get_data(as_text=True)
    csrf_token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    mutation_paths = []

    class JSONResponse(BytesIO):
        status = 200

    def open_upstream(upstream, timeout):
        if upstream.full_url.endswith("/users/me"):
            return JSONResponse(json.dumps({"user": {
                "email_verified": True, **user,
            }}).encode())
        if upstream.full_url.endswith("/auth/csrf"):
            return JSONResponse(b'{"csrf_token": "users-csrf-token"}')
        mutation_paths.append(upstream.full_url)
        assert upstream.method == "PUT"
        assert json.loads(upstream.data) == {"availability": "evening"}
        return JSONResponse(json.dumps({"user": {"id": "student-id"}}).encode())

    monkeypatch.setattr(client.application.extensions["users_opener"], "open", open_upstream)
    response = client.post(
        "/preferences?type=learning",
        data={
            "csrf_token": csrf_token,
            "visual": "5",
            "auditory": "2",
            "reading_writing": "7",
            "kinesthetic": "1",
            "availability": "evening",
            "location": "online",
            "budget": "15",
        },
    )

    assert response.status_code == 302
    assert response.location == "/preferences?type=learning"
    assert mutation_paths == ["http://users.test/users/me/preferences/availability/learning"]


def test_tutor_without_teaching_preferences_is_sent_to_set_them(frontend):
    client, serve = frontend
    serve({"roles": ["tutor"], "teaching_preferences_completed": False})
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert response.location == "/preferences?type=teaching"


def test_tutor_with_teaching_preferences_reaches_the_dashboard(frontend):
    client, serve = frontend
    serve({ "id": "tutor-id", "roles": ["tutor"], "teaching_preferences_completed": True})
    assert client.get("/dashboard").status_code == 200


def test_tutor_account_shows_preferences_for_active_role(frontend):
    client, serve = frontend
    serve({
        "id": "1234",
        "roles": ["student", "tutor"], "teaching_preferences_completed": True,
        "learning_preferences_completed": True,
        "preferences": {
            "learning": {"styles": {"visual": 9}, "availability": "morning", "location": "online"},
            "teaching": {"styles": {"visual": 3}, "availability": "evening", "location": "online"},
        },
    })
    html = client.get("/dashboard").get_data(as_text=True)
    assert "Tutor Dashboard" in html
    assert "tutor_dashboard.css" in html
    html = client.get("/account").get_data(as_text=True)
    assert 'href="/preferences?type=teaching"' in html
    assert '<span>3<span class="profile-score-max"> / 10</span></span>' in html
    csrf_token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    assert client.post("/dashboard/switch/student", data={"csrf_token": csrf_token}).status_code == 302
    html = client.get("/account").get_data(as_text=True)
    assert 'href="/preferences?type=learning"' in html
    assert '<span>9<span class="profile-score-max"> / 10</span></span>' in html


@pytest.mark.parametrize("roles", [["student"], ["tutor"], ["student", "tutor"]])
def test_account_links_preferences_for_active_role(frontend, roles):
    client, serve = frontend
    serve({
        "roles": roles, "email": "a@example.test",
        "preferences": {
            "learning": {"styles": {}, "availability": "flexible", "location": "online"},
            "teaching": {"styles": {}, "availability": "flexible", "location": "online"},
        },
    })
    html = client.get("/account").get_data(as_text=True)
    kind = "teaching" if "tutor" in roles else "learning"
    other_kind = "learning" if kind == "teaching" else "teaching"
    assert f'href="/preferences?type={kind}"' in html
    assert f'href="/preferences?type={other_kind}"' not in html
    assert f'{kind.capitalize()} preferences' in html
