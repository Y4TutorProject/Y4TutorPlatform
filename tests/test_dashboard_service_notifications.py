"""The dashboard passes payments' and reviews' notifications on to notification_svc (decision 038)."""
import hashlib
import hmac
import json

import pytest
import requests

from dashboard_svc.app import create_app

SECRET = "service-secret"
NOTE = {"key": "paid:session-1", "type": "payment_received", "recipientId": "tutor-1", "role": "tutor",
        "payload": {"amount": "€25.00", "session_date": "3 January", "session_time": "14:30"}}


class Response:
    def __init__(self, status, body):
        self.status_code, self.body = status, body

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


@pytest.fixture
def notification_svc(monkeypatch):
    """Stands in for notification_svc. `posted` records (url, headers, body); set `post_status`,
    `items` (the person's newest notifications) or `down` to change its answers."""
    svc = type("Svc", (), {"posted": [], "fetched": [], "post_status": 201, "items": [], "down": False})()

    def post(url, data, headers, timeout):
        if svc.down:
            raise requests.ConnectionError()
        svc.posted.append((url, headers, json.loads(data)))
        return Response(svc.post_status, {"id": "n-1"})

    def get(url, headers, timeout, allow_redirects):
        if svc.down:
            raise requests.ConnectionError()
        svc.fetched.append(url)
        return Response(200, {"items": svc.items})

    monkeypatch.setattr("notification_handler.requests.post", post)
    monkeypatch.setattr("notification_handler.requests.get", get)
    return svc


@pytest.fixture
def client():
    # CSRF stays on, as in deployment: services sign instead.
    return create_app({"TESTING": True, "SECRET_KEY": "k", "NOTIFICATIONS_SHARED_SECRET": SECRET,
                       "DASHBOARD_SHARED_SECRET": "dash-secret",
                       "NOTIFICATIONS_API_URL": "http://notifications.test"}).test_client()


def send(client, note, secret=SECRET):
    body = json.dumps(note).encode()
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Service-Signature"] = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/internal/notifications", data=body, headers=headers)


def test_a_signed_notification_is_passed_on_with_its_key(client, notification_svc):
    response = send(client, NOTE)

    assert (response.status_code, response.get_json()) == (201, {"sent": True})
    url, headers, body = notification_svc.posted[0]
    assert url == "http://notifications.test/send_notification/payment_received"
    assert body == {"recipient_id": "tutor-1", "recipient_role": "tutor",
                    "payload": {**NOTE["payload"], "ref": "paid:session-1"}}
    raw = json.dumps(body, separators=(",", ":")).encode()
    assert headers["X-Dashboard-Signature"] == hmac.new(b"dash-secret", raw, hashlib.sha256).hexdigest()


@pytest.mark.parametrize("secret", [None, "wrong"])
def test_it_must_be_signed_with_the_shared_secret(client, notification_svc, secret):
    assert send(client, NOTE, secret=secret).status_code == 401
    assert notification_svc.posted == []


def test_nothing_is_accepted_without_the_secret_set(notification_svc):
    client = create_app({"TESTING": True, "SECRET_KEY": "k"}).test_client()
    assert send(client, NOTE).status_code == 401


@pytest.mark.parametrize("changes", [
    {"type": "message_new"},                        # not one services may send
    {"type": "refund_issued"},                      # refunds go to students
    {"role": "college_admin"},
    {"key": ""},
    {"recipientId": None},
    {"payload": {"actor_name": "Someone"}},         # not a value this type uses
    {"payload": {"amount": "x" * 101}},
    {"payload": {"amount": {"nested": True}}},
    {"payload": "not an object"},
])
def test_only_the_service_types_with_their_own_values_are_passed_on(client, notification_svc, changes):
    assert send(client, {**NOTE, **changes}).status_code == 400
    assert notification_svc.posted == []


def test_a_retry_already_saved_is_not_sent_again(client, notification_svc):
    """The first try was saved but its email failed or took too long, so the service tried again."""
    notification_svc.items = [{"payload": {"ref": "other"}}, {"payload": {"ref": "paid:session-1"}}]
    response = send(client, {**NOTE, "retry": True})

    assert (response.status_code, response.get_json()) == (200, {"sent": True, "alreadySent": True})
    assert notification_svc.fetched == ["http://notifications.test/user_notifications/tutor-1"]
    assert notification_svc.posted == []


def test_a_retry_not_saved_yet_is_sent(client, notification_svc):
    notification_svc.items = [{"payload": {}}, {"payload": None}]
    assert send(client, {**NOTE, "retry": True}).status_code == 201
    assert len(notification_svc.posted) == 1


def test_a_first_try_does_not_look_first(client, notification_svc):
    send(client, NOTE)
    assert notification_svc.fetched == []


@pytest.mark.parametrize("status, answer", [(400, 400), (500, 502), (503, 502)])
def test_notification_svc_answers_are_passed_back(client, notification_svc, status, answer):
    notification_svc.post_status = status
    assert send(client, NOTE).status_code == answer


def test_notification_svc_down_means_try_again(client, notification_svc):
    notification_svc.down = True
    assert send(client, NOTE).status_code == 502
    assert send(client, {**NOTE, "retry": True}).status_code == 502


def test_review_rating_is_a_number_of_stars(client, notification_svc):
    note = {"key": "review_received:r1", "type": "review_received", "recipientId": "s-1", "role": "student",
            "payload": {"rating": 4}}
    assert send(client, note).status_code == 201
    assert send(client, {**note, "payload": {"rating": 9}}).status_code == 400
