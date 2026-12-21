import hashlib
import hmac
import json
import time

import mongomock
import pytest

from payments_svc.app import create_app
from payments_svc.payments_dao.MongoPaymentsDAO import MongoPaymentsDAO
from payments_svc.providers.PaymentProvider import PaymentEvent, PaymentProvider
from payments_svc.providers.StripeProvider import StripeProvider

EVENTS_SECRET = "events-secret"
WEBHOOK_SECRET = "whsec_test"
SESSION = {"id": "session-1", "tutorId": "tutor-1", "studentId": "student-1", "price": 2500}


def sign(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr(
        "payments_svc.payments_dao.MongoPaymentsDAO.MongoClient", mongomock.MongoClient,
    )
    dao = MongoPaymentsDAO(uri="mongodb://localhost")
    dao.setup_database()
    return dao


@pytest.fixture
def client(dao):
    return create_app(
        {"EVENTS_SHARED_SECRET": EVENTS_SECRET},
        dao=dao,
        provider=StripeProvider("sk_test_key", WEBHOOK_SECRET),
    ).test_client()


def send_session_event(client, event, session=SESSION, secret=EVENTS_SECRET):
    body = json.dumps({"event": event, "session": session}).encode()
    return client.post("/events/sessions", data=body, content_type="application/json",
                       headers={"X-Sessions-Signature": sign(secret, body)})


def send_webhook(client, event_type="payment_intent.succeeded", secret=WEBHOOK_SECRET, sent_at=None):
    body = json.dumps({"id": "evt_1", "object": "event", "type": event_type, "data": {"object": {}}}).encode()
    sent_at = str(int(sent_at or time.time()))
    signature = sign(secret, f"{sent_at}.".encode() + body)
    return client.post("/webhooks/stripe", data=body,
                       headers={"Stripe-Signature": f"t={sent_at},v1={signature}"})


def payments(dao):
    return list(dao.payments.find({}, {"_id": 0}))


def test_health(client):
    assert client.get("/health").status_code == 200


def test_booking_saves_a_payment_record(client, dao):
    assert send_session_event(client, "session.booked").status_code == 200
    assert payments(dao) == [{
        "sessionId": "session-1", "tutorId": "tutor-1", "studentId": "student-1",
        "amount": 2500, "sessionStatus": "booked",
    }]


@pytest.mark.parametrize("status", ["completed", "cancelled"])
def test_later_events_update_the_same_record(client, dao, status):
    send_session_event(client, "session.booked")
    assert send_session_event(client, f"session.{status}").status_code == 200
    # A repeated booking must not undo it.
    send_session_event(client, "session.booked")
    assert [payment["sessionStatus"] for payment in payments(dao)] == [status]


def test_record_is_created_if_the_booking_event_was_missed(client, dao):
    send_session_event(client, "session.completed")
    assert payments(dao)[0]["amount"] == 2500
    assert payments(dao)[0]["sessionStatus"] == "completed"


def test_session_events_need_a_valid_signature(client, dao):
    assert send_session_event(client, "session.booked", secret="wrong").status_code == 401
    assert client.post("/events/sessions", json={"event": "session.booked", "session": SESSION}).status_code == 401
    assert payments(dao) == []


def test_session_events_are_refused_without_a_secret(dao):
    client = create_app({"EVENTS_SHARED_SECRET": ""}, dao=dao,
                        provider=StripeProvider("sk_test_key", WEBHOOK_SECRET)).test_client()
    assert send_session_event(client, "session.booked", secret="").status_code == 401


@pytest.mark.parametrize("event, session, error", [
    ("session.moved", SESSION, "Unknown event"),
    (["session.booked"], SESSION, "Unknown event"),
    ("session.booked", None, "Session details are missing"),
    ("session.booked", {"id": "session-1"}, "Session details are missing"),
])
def test_bad_session_events_are_refused(client, dao, event, session, error):
    response = send_session_event(client, event, session)
    assert response.status_code == 400
    assert response.get_json() == {"error": error}
    assert payments(dao) == []


def test_webhook_is_handled_once(client, dao, caplog):
    caplog.set_level("INFO")
    assert send_webhook(client).status_code == 200
    assert send_webhook(client).status_code == 200
    assert caplog.text.count("Received payment event payment.succeeded") == 1
    assert list(dao.provider_events.find({}, {"_id": 0})) == [
        {"provider": "stripe", "id": "evt_1", "type": "payment.succeeded"},
    ]


def test_failed_webhook_can_be_sent_again(client, dao, monkeypatch):
    def fail(*args):
        raise RuntimeError("handling failed")

    monkeypatch.setattr(client.application.logger, "info", fail)
    assert send_webhook(client).status_code == 500
    assert dao.provider_events.count_documents({}) == 0
    monkeypatch.undo()
    assert send_webhook(client).status_code == 200
    assert dao.provider_events.count_documents({}) == 1


@pytest.mark.parametrize("stripe_type, our_type", [
    ("payment_intent.payment_failed", "payment.failed"),
    ("customer.created", "ignored"),
])
def test_stripe_event_names_are_translated(client, dao, stripe_type, our_type):
    send_webhook(client, stripe_type)
    assert dao.provider_events.find_one()["type"] == our_type


def test_webhook_needs_a_valid_recent_signature(client, dao):
    assert send_webhook(client, secret="whsec_wrong").status_code == 400
    assert send_webhook(client, sent_at=time.time() - 3600).status_code == 400
    assert client.post("/webhooks/stripe", data=b"{}").status_code == 400
    assert dao.provider_events.count_documents({}) == 0


def test_another_provider_can_be_used(dao):
    class OtherProvider(PaymentProvider):
        name = "other"

        def read_webhook(self, body, headers):
            return PaymentEvent(id="evt_1", type="payment.succeeded")

    client = create_app({}, dao=dao, provider=OtherProvider()).test_client()
    assert client.post("/webhooks/other").status_code == 200
    assert client.post("/webhooks/stripe").status_code == 404


@pytest.mark.parametrize("settings, message", [
    ({"STRIPE_SECRET_KEY": "sk_live_key"}, "test key"),
    ({"STRIPE_SECRET_KEY": "rk_live_key"}, "test key"),
    ({"STRIPE_SECRET_KEY": ""}, "must be set"),
    ({"STRIPE_WEBHOOK_SECRET": ""}, "must be set"),
    ({"PAYMENT_PROVIDER": "unknown"}, "Unknown payment provider"),
])
def test_bad_settings_stop_the_service_starting(dao, settings, message):
    config = {"PAYMENT_PROVIDER": "stripe", "STRIPE_SECRET_KEY": "sk_test_key",
              "STRIPE_WEBHOOK_SECRET": WEBHOOK_SECRET, **settings}
    with pytest.raises(RuntimeError, match=message):
        create_app(config, dao=dao)
