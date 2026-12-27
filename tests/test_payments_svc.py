import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone

import mongomock
import pytest
import requests
import stripe

from payments_svc import sessions_client, worker
from payments_svc.app import create_app
from payments_svc.payments_dao.MongoPaymentsDAO import MongoPaymentsDAO
from payments_svc.providers.PaymentProvider import PaymentEvent, PaymentProvider, ProviderError
from payments_svc.providers.StripeProvider import StripeProvider
from payments_svc.sessions_client import SessionsClient, SessionsUnavailable

DASHBOARD_SECRET = "dashboard-secret"
EVENTS_SECRET = "events-secret"
WEBHOOK_SECRET = "whsec_test"
NOW = datetime.now(timezone.utc)
PROPOSAL = {"id": "session-1", "tutorId": "tutor-1", "studentId": "student-1", "price": 2500}


def sign(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class FakeProvider(StripeProvider):
    """Reads real Stripe webhooks but makes no requests to Stripe."""

    def __init__(self):
        super().__init__("sk_test_key", WEBHOOK_SECRET)
        self.checkouts, self.refunds, self.down = [], [], False

    def create_checkout(self, payment, success_url, cancel_url):
        if self.down:
            raise ProviderError("down")
        self.checkouts.append((payment["sessionId"], payment["checkoutAttempt"], payment["amount"], success_url, cancel_url))
        return f"https://pay.test/{payment['checkoutAttempt']}"

    def refund(self, provider_payment_id, amount=None):
        if self.down:
            raise ProviderError("down")
        self.refunds.append(provider_payment_id if amount is None else (provider_payment_id, amount))


class FakeSessions:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    def confirm(self, session_id):
        self.asked.append(session_id)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr(
        "payments_svc.payments_dao.MongoPaymentsDAO.MongoClient", mongomock.MongoClient,
    )
    dao = MongoPaymentsDAO(uri="mongodb://localhost")
    dao.setup_database()
    return dao


@pytest.fixture
def provider():
    return FakeProvider()


@pytest.fixture
def client(dao, provider):
    return create_app({
        "DASHBOARD_SHARED_SECRET": DASHBOARD_SECRET, "EVENTS_SHARED_SECRET": EVENTS_SECRET,
        "PUBLIC_BASE_URL": "http://site.test/", "PLATFORM_FEE_PERCENT": 15,
    }, dao=dao, provider=provider).test_client()


def dashboard_post(client, path, payload, secret=DASHBOARD_SECRET):
    body = json.dumps(payload).encode()
    return client.post(path, data=body, content_type="application/json",
                       headers={"X-Dashboard-Signature": sign(secret, body)})


def checkout(client, **changes):
    return dashboard_post(client, "/checkouts", {"proposal": {**PROPOSAL, **changes}})


def send_session_event(client, event, secret=EVENTS_SECRET, **changes):
    session = {**PROPOSAL, "startTime": (NOW + timedelta(days=7)).isoformat(),
               "cancelledBy": None, "cancelledAt": None, **changes}
    body = json.dumps({"event": event, "session": session}).encode()
    return client.post("/events/sessions", data=body, content_type="application/json",
                       headers={"X-Sessions-Signature": sign(secret, body)})


def cancel(client, by, notice):
    """Send the event for a cancellation made this long before the start."""
    return send_session_event(client, "session.cancelled", cancelledBy=by, cancelledAt=NOW.isoformat(),
                              startTime=(NOW + notice).isoformat())


def send_webhook(client, event_id="evt_1", payment_id="pi_1", secret=WEBHOOK_SECRET, sent_at=None,
                 event_type="checkout.session.completed", **changes):
    checkout_data = {"object": "checkout.session", "payment_status": "paid", "payment_intent": payment_id,
                     "metadata": {"sessionId": "session-1"}, **changes}
    body = json.dumps({"id": event_id, "object": "event", "type": event_type, "data": {"object": checkout_data}}).encode()
    sent_at = str(int(sent_at or time.time()))
    signature = sign(secret, f"{sent_at}.".encode() + body)
    return client.post("/webhooks/stripe", data=body,
                       headers={"Stripe-Signature": f"t={sent_at},v1={signature}"})


def payment(dao):
    return dao.payments.find_one({"sessionId": "session-1"}, {"_id": 0})


def held_payment(client, dao):
    """A payment for a session that is booked."""
    checkout(client)
    send_webhook(client)
    worker.book_paid_sessions(dao, FakeSessions())
    assert payment(dao)["status"] == "held"


def test_health(client):
    assert client.get("/health").status_code == 200


# Checkout

def test_checkout_uses_the_agreed_price(client, dao, provider):
    response = checkout(client)
    assert (response.status_code, response.json) == (200, {"url": "https://pay.test/1"})
    assert provider.checkouts == [
        ("session-1", 1, 2500, "http://site.test/dashboard?paid=session-1", "http://site.test/dashboard")]
    saved = payment(dao)
    assert (saved["status"], saved["amount"], saved["platformPercent"]) == ("awaiting_payment", 2500, 15)


def test_asking_again_continues_the_same_checkout(client, provider):
    assert checkout(client).json == checkout(client).json
    assert len(provider.checkouts) == 1


def test_expired_checkout_is_replaced(client, dao, provider):
    checkout(client)
    dao.payments.update_one({}, {"$set": {"checkoutExpiresAt": (NOW - timedelta(minutes=1)).isoformat()}})
    assert checkout(client).json == {"url": "https://pay.test/2"}
    assert dao.payments.count_documents({}) == 1


def test_checkout_can_be_tried_again_after_the_provider_fails(client, dao, provider):
    provider.down = True
    assert checkout(client).status_code == 502
    provider.down = False
    assert checkout(client).json == {"url": "https://pay.test/1"}
    # Too little time left to open the first one, so it starts a new one.
    dao.payments.update_one({}, {"$unset": {"checkoutUrl": ""},
                                 "$set": {"checkoutExpiresAt": (NOW + timedelta(minutes=20)).isoformat()}})
    assert checkout(client).json == {"url": "https://pay.test/2"}


def test_a_paid_session_cannot_be_paid_for_again(client, provider):
    checkout(client)
    send_webhook(client)
    assert checkout(client).status_code == 409
    assert len(provider.checkouts) == 1


@pytest.mark.parametrize("changes", [{"id": None}, {"price": 0}, {"price": "2500"}, {"price": True}])
def test_bad_checkouts_are_refused(client, dao, changes):
    assert checkout(client, **changes).status_code == 400
    assert payment(dao) is None


@pytest.mark.parametrize("path", ["/checkouts", "/payments/lookup"])
def test_dashboard_routes_need_its_signature(client, path):
    assert client.post(path, json={}).status_code == 401
    assert dashboard_post(client, path, {}, secret="wrong").status_code == 401
    assert dashboard_post(client, path, {}).status_code == 400


# Webhooks

def test_payment_is_recorded_once(client, dao):
    checkout(client)
    assert send_webhook(client).status_code == 200
    assert send_webhook(client).status_code == 200
    assert send_webhook(client, event_id="evt_2").status_code == 200  # same payment, different event
    assert (payment(dao)["status"], payment(dao)["providerPaymentId"]) == ("confirming", "pi_1")
    assert "duplicatePayments" not in payment(dao)


@pytest.mark.parametrize("changes", [
    {"event_type": "payment_intent.succeeded"},
    {"payment_status": "unpaid"},
    {"metadata": {}},
    {"metadata": {"sessionId": "someone-elses"}},
])
def test_other_webhooks_change_nothing(client, dao, changes):
    checkout(client)
    assert send_webhook(client, **changes).status_code == 200
    assert payment(dao)["status"] == "awaiting_payment"


def test_failed_webhook_can_be_sent_again(client, dao, monkeypatch):
    checkout(client)
    real = dao.mark_paid

    def fail(*args):
        raise RuntimeError("database problem")

    monkeypatch.setattr(dao, "mark_paid", fail)
    assert send_webhook(client).status_code == 500
    monkeypatch.setattr(dao, "mark_paid", real)
    assert send_webhook(client).status_code == 200
    assert payment(dao)["status"] == "confirming"


def test_webhook_needs_a_valid_recent_signature(client, dao):
    checkout(client)
    assert send_webhook(client, secret="whsec_wrong").status_code == 400
    assert send_webhook(client, sent_at=time.time() - 3600).status_code == 400
    assert client.post("/webhooks/stripe", data=b"{}").status_code == 400
    assert payment(dao)["status"] == "awaiting_payment"


# Booking paid sessions

def test_paid_session_is_booked(client, dao):
    checkout(client)
    sessions = FakeSessions()
    assert worker.book_paid_sessions(dao, sessions) is True
    assert sessions.asked == []  # not paid yet
    send_webhook(client)
    worker.book_paid_sessions(dao, sessions)
    worker.book_paid_sessions(dao, sessions)
    assert sessions.asked == ["session-1"]
    assert payment(dao)["status"] == "held"


def test_payment_is_refunded_if_the_session_cannot_be_booked(client, dao, provider):
    checkout(client)
    send_webhook(client)
    worker.book_paid_sessions(dao, FakeSessions(False))
    assert worker.make_refunds(dao, provider, NOW) is True
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == ["pi_1"]
    assert (payment(dao)["status"], payment(dao)["refundReason"]) == ("refunded", "not_booked")


def test_booking_is_tried_again_when_sessions_is_down(client, dao):
    checkout(client)
    send_webhook(client)
    assert worker.book_paid_sessions(dao, FakeSessions(SessionsUnavailable("down"))) is False
    assert payment(dao)["status"] == "confirming"
    worker.book_paid_sessions(dao, FakeSessions())
    assert payment(dao)["status"] == "held"


def test_second_payment_for_a_session_is_refunded(client, dao, provider):
    held_payment(client, dao)
    send_webhook(client, event_id="evt_2", payment_id="pi_2")
    worker.make_refunds(dao, provider, NOW)
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == ["pi_2"]
    assert payment(dao)["status"] == "held"


# Cancelling

@pytest.mark.parametrize("by, notice", [
    ("tutor", timedelta(hours=1)),
    ("admin", timedelta(hours=1)),
])
def test_cancellation_is_refunded(client, dao, provider, by, notice):
    held_payment(client, dao)
    assert cancel(client, by, notice).status_code == 200
    worker.make_refunds(dao, provider, NOW)
    cancel(client, by, notice)  # sent twice
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == ["pi_1"]
    assert (payment(dao)["status"], payment(dao)["sessionStatus"]) == ("refunded", "cancelled")


def test_cancelling_after_an_account_review_is_refunded_in_full(client, dao, provider):
    """Even late, as the platform held the session (decision 034). The tutor is not asked."""
    held_payment(client, dao)
    send_session_event(client, "session.cancelled", cancelledBy="student", cancelledAt=NOW.isoformat(),
                       startTime=(NOW - timedelta(hours=2)).isoformat(), cancelledAfterReview=True)
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == ["pi_1"]
    assert (payment(dao)["status"], payment(dao)["refundReason"]) == ("refunded", "cancelled_after_review")


def test_refund_is_tried_again_after_the_provider_fails(client, dao, provider):
    held_payment(client, dao)
    cancel(client, "tutor", timedelta(hours=1))
    provider.down = True
    assert worker.make_refunds(dao, provider, NOW) is False
    assert payment(dao)["status"] == "refund_pending"
    provider.down = False
    assert worker.make_refunds(dao, provider, NOW) is True
    assert provider.refunds == ["pi_1"]


def test_cancelling_before_payments_knows_it_was_booked_is_refunded(client, dao, provider):
    checkout(client)
    send_webhook(client)
    cancel(client, "tutor", timedelta(hours=1))
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == ["pi_1"]


LATE = timedelta(hours=23, minutes=59)


def paid_weeks_ago(dao):
    """Fees only apply once the 14-day cooling-off period after paying is over."""
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {"paidAt": (NOW - timedelta(days=15)).isoformat()}})


@pytest.mark.parametrize("notice", [timedelta(hours=24), LATE, timedelta(days=20)])
def test_cancelling_within_14_days_of_paying_is_refunded_in_full(client, dao, provider, notice):
    held_payment(client, dao)
    cancel(client, "student", notice)
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == ["pi_1"]
    assert (payment(dao)["status"], payment(dao)["refundReason"]) == ("refunded", "cooling_off")


def test_the_cooling_off_period_ends_14_days_after_paying(client, dao):
    held_payment(client, dao)
    found = dashboard_post(client, "/payments/lookup", {"sessionIds": ["session-1"]}).json["payments"]["session-1"]
    paid = datetime.fromisoformat(payment(dao)["paidAt"])
    assert datetime.fromisoformat(found["coolingOffEndsAt"]) == paid + timedelta(days=14)


def test_after_14_days_a_student_cancelling_pays_the_fixed_fee(client, dao, provider):
    held_payment(client, dao)
    paid_weeks_ago(dao)
    assert cancel(client, "student", timedelta(hours=24)).status_code == 200
    assert payment(dao)["status"] == "fee_refund_pending"
    assert worker.make_refunds(dao, provider, NOW) is True
    cancel(client, "student", timedelta(hours=24))  # sent twice
    worker.make_refunds(dao, provider, NOW)
    # 3.25% + 25c of €25 is €1.06, so €1, plus €1 hosting.
    assert provider.refunds == [("pi_1", 2300)]
    saved = payment(dao)
    assert (saved["status"], saved["refundReason"], saved["refundedAmount"]) == ("refunded", "student_cancelled", 2300)
    assert saved["cancellationFee"] == {"fixedFee": 200, "late": False, "platformFee": 0, "total": 200}
    assert saved["cancellation"] == {"by": "student", "late": False}


def test_the_refund_is_worked_out_from_when_the_student_first_asked(client, dao, provider):
    """They asked to reschedule instead two days before, and the tutor declined on the day."""
    held_payment(client, dao)
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {"paidAt": (NOW - timedelta(days=30)).isoformat()}})
    send_session_event(client, "session.cancelled", cancelledBy="student", cancelledAt=NOW.isoformat(),
                       startTime=(NOW + LATE).isoformat(), cancelNoticeFrom=(NOW - timedelta(days=2)).isoformat())
    assert payment(dao)["status"] == "fee_refund_pending"


def test_a_fee_refund_is_tried_again_after_the_provider_fails(client, dao, provider):
    held_payment(client, dao)
    paid_weeks_ago(dao)
    cancel(client, "student", timedelta(days=2))
    provider.down = True
    assert worker.make_refunds(dao, provider, NOW) is False
    assert payment(dao)["status"] == "fee_refund_pending"
    provider.down = False
    assert worker.make_refunds(dao, provider, NOW) is True
    assert provider.refunds == [("pi_1", 2300)]


def test_nothing_is_refunded_when_the_fee_is_the_whole_price(client, dao, provider):
    checkout(client, price=100)  # €1, and the fee is €1 plus the platform share, capped at the price
    send_webhook(client)
    worker.book_paid_sessions(dao, FakeSessions())
    paid_weeks_ago(dao)
    cancel(client, "student", timedelta(days=2))
    worker.make_refunds(dao, provider, NOW)
    assert (provider.refunds, payment(dao)["status"], payment(dao)["refundedAmount"]) == ([], "refunded", 0)


def test_late_events_do_not_undo_the_session_status(client, dao):
    held_payment(client, dao)
    send_session_event(client, "session.completed")
    send_session_event(client, "session.booked")
    assert (payment(dao)["sessionStatus"], payment(dao)["status"]) == ("completed", "held")


def test_session_events_need_a_valid_signature(client, dao):
    held_payment(client, dao)
    assert send_session_event(client, "session.cancelled", secret="wrong").status_code == 401
    assert client.post("/events/sessions", json={"event": "session.cancelled"}).status_code == 401
    assert payment(dao)["status"] == "held"


def test_session_events_are_refused_without_a_secret(dao, provider):
    client = create_app({"EVENTS_SHARED_SECRET": ""}, dao=dao, provider=provider).test_client()
    assert send_session_event(client, "session.booked", secret="").status_code == 401


def test_bad_and_unknown_session_events(client, dao):
    assert send_session_event(client, "session.moved").json == {"error": "Unknown event"}
    assert send_session_event(client, "session.booked", id=None).json == {"error": "Session details are missing"}
    assert send_session_event(client, "session.booked").status_code == 200  # a session from before payments
    assert payment(dao) is None


def test_lookup_hides_provider_details(client, dao):
    held_payment(client, dao)
    found = dashboard_post(client, "/payments/lookup", {"sessionIds": ["session-1", "other"]}).json["payments"]
    assert found == {"session-1": {"sessionId": "session-1", "status": "held", "amount": 2500,
                                   "refundReason": None, "cancellationFee": None, "refundReviewEndsAt": None,
                                   "disputeEndsAt": None, "reprice": None,
                                   "disputeKind": None, "disputeDecision": None, "refundedAmount": None,
                                   "complaintReviewEndsAt": None, "chargebackStatus": None, "tip": None,
                                   "coolingOffEndsAt": found["session-1"]["coolingOffEndsAt"]}}


@pytest.mark.parametrize("price, fixed", [
    (50, 100),       # card fee 27c rounds to €0, plus €1 hosting
    (2500, 200),     # €1.06 rounds to €1
    (6000, 300),     # €2.20 rounds to €2
    (5000, 300),     # €1.88 rounds to €2
    (100_000, 3400),  # €32.75 rounds to €33
])
def test_the_fixed_fee_is_the_non_eu_card_fee_to_the_nearest_euro_plus_hosting(price, fixed):
    from payments_svc.refund_policy import cancellation_fees, fixed_fee
    assert fixed_fee(price) == fixed
    card_fee = price * 0.0325 + 25
    assert fixed > card_fee  # always covers the card fee
    fees = cancellation_fees(price, 15)
    assert fees == {"fixedFee": fixed, "early": min(fixed, price), "late": min(fixed + price * 15 // 100, price)}


def test_lookup_gives_the_cancellation_fees_for_each_price(client):
    reply = dashboard_post(client, "/payments/lookup", {"sessionIds": ["x"], "prices": [2500, 2500, 50]}).json
    assert reply["cancellationFees"] == {"2500": {"fixedFee": 200, "early": 200, "late": 575},
                                         "50": {"fixedFee": 100, "early": 50, "late": 50}}
    for prices in ("2500", [0], [25.5]):
        assert dashboard_post(client, "/payments/lookup", {"sessionIds": ["x"], "prices": prices}).status_code == 400


# Providers and settings

def test_another_provider_can_be_used(dao):
    class OtherProvider(PaymentProvider):
        name = "other"
        card_fee = create_account = account_link = account_ready = send_payout = None

        def create_checkout(self, payment, success_url, cancel_url):
            return "https://other.test"

        def refund(self, provider_payment_id):
            pass

        def read_webhook(self, body, headers):
            return PaymentEvent(id="evt_1", type="ignored")

    client = create_app({}, dao=dao, provider=OtherProvider()).test_client()
    assert client.post("/webhooks/other").status_code == 200
    assert client.post("/webhooks/stripe").status_code == 404


def test_stripe_requests(monkeypatch):
    provider = StripeProvider("sk_test_key", WEBHOOK_SECRET)
    calls = []

    class Checkout:
        url = "https://checkout.test"

    monkeypatch.setattr(provider.client.v1.checkout.sessions, "create",
                        lambda params, options: calls.append((params, options)) or Checkout())
    url = provider.create_checkout({"sessionId": "s1", "amount": 2500, "checkoutAttempt": 2,
                                    "checkoutExpiresAt": "2026-12-18T12:00:00+00:00"}, "http://ok", "http://back")
    params, options = calls[0]
    assert url == "https://checkout.test"
    assert params["line_items"][0]["price_data"]["unit_amount"] == 2500
    assert params["metadata"] == params["payment_intent_data"]["metadata"] == {"sessionId": "s1"}
    assert params["expires_at"] == 1797595200
    assert options == {"idempotency_key": "checkout-s1-2"}

    def refuse(params, options):
        raise stripe.InvalidRequestError("no", None, code=refuse.code)

    monkeypatch.setattr(provider.client.v1.refunds, "create", refuse)
    refuse.code = "charge_already_refunded"
    provider.refund("pi_1")
    refuse.code = "resource_missing"
    with pytest.raises(ProviderError):
        provider.refund("pi_1")


@pytest.mark.parametrize("status, answer", [(200, True), (201, True), (404, False), (409, False), (401, None), (503, None)])
def test_asking_sessions_to_book(monkeypatch, status, answer):
    reply = requests.Response()
    reply.status_code = status

    def fake_post(url, data, timeout, headers):
        assert url == "http://sessions/internal/payments/confirm"
        assert json.loads(data) == {"proposalId": "s1"}
        assert headers["X-Payments-Signature"] == sign(EVENTS_SECRET, data)
        return reply

    monkeypatch.setattr(sessions_client.requests, "post", fake_post)
    sessions = SessionsClient("http://sessions/", EVENTS_SECRET)
    if answer is None:
        with pytest.raises(SessionsUnavailable):
            sessions.confirm("s1")
    else:
        assert sessions.confirm("s1") is answer


@pytest.mark.parametrize("settings, message", [
    ({"STRIPE_SECRET_KEY": "sk_live_key"}, "test key"),
    ({"STRIPE_SECRET_KEY": "rk_live_key"}, "test key"),
    ({"STRIPE_SECRET_KEY": ""}, "must be set"),
    ({"STRIPE_WEBHOOK_SECRET": ""}, "must be set"),
    ({"PAYMENT_PROVIDER": "unknown"}, "Unknown payment provider"),
    ({"PLATFORM_FEE_PERCENT": "101"}, "PLATFORM_FEE_PERCENT"),
    ({"PLATFORM_FEE_PERCENT": "12.5"}, "PLATFORM_FEE_PERCENT"),
])
def test_bad_settings_stop_the_service_starting(dao, settings, message):
    config = {"PAYMENT_PROVIDER": "stripe", "STRIPE_SECRET_KEY": "sk_test_key",
              "STRIPE_WEBHOOK_SECRET": WEBHOOK_SECRET, **settings}
    with pytest.raises(RuntimeError, match=message):
        create_app(config, dao=dao)


# Dispute period

END = datetime(2999, 1, 1, 12, tzinfo=timezone.utc)


def test_payment_is_held_for_24_hours_after_the_scheduled_end(client, dao):
    held_payment(client, dao)
    dao.end_dispute_periods(END + timedelta(days=9))
    assert payment(dao)["status"] == "held"  # not completed yet
    send_session_event(client, "session.completed", endTime=END.isoformat())
    send_session_event(client, "session.completed", endTime=(END + timedelta(days=1)).isoformat())  # repeated
    assert payment(dao)["disputeEndsAt"] == "2999-01-02T12:00:00+00:00"
    dao.end_dispute_periods(END + timedelta(hours=23, minutes=59))
    assert payment(dao)["status"] == "held"
    dao.end_dispute_periods(END + timedelta(hours=24))
    assert payment(dao)["status"] == "payout_due"


def skip(client, user_id="student-1"):
    return dashboard_post(client, "/test/skip-dispute-period", {"sessionId": "session-1", "userId": user_id})


def test_skipping_the_dispute_period_is_only_for_development(client, dao):
    held_payment(client, dao)
    send_session_event(client, "session.completed", endTime=END.isoformat())
    assert skip(client).status_code == 404
    assert payment(dao)["status"] == "held"


def test_skipping_the_dispute_period(client, dao):
    client.application.config["DEV_MODE"] = True
    held_payment(client, dao)
    assert skip(client).status_code == 409  # not completed yet
    send_session_event(client, "session.completed", endTime=END.isoformat())
    assert skip(client, "someone-else").status_code == 409
    assert skip(client).json == {"status": "payout_due"}
    assert skip(client).status_code == 409
    assert dashboard_post(client, "/test/skip-dispute-period", {}, secret="wrong").status_code == 401
    assert dashboard_post(client, "/test/skip-dispute-period", {}).status_code == 400
