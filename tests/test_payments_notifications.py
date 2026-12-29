"""Payments tells tutors and students about money through notification_svc."""
import hashlib
import hmac
import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from payments_svc import worker
from payments_svc.notifications_client import NotificationsClient, NotificationsUnavailable, euro, session_when
from test_payments_svc import (  # noqa: F401 (fixtures)
    NOW, PROPOSAL, FakeSessions, checkout, client, dao, held_payment, payment, provider, send_session_event,
    send_webhook,
)

START = "2027-01-03T14:30:00+00:00"


class FakeNotifications:
    """Stands in for notification_svc. `answer` is True (saved), False (refused) or an error."""

    configured = True

    def __init__(self):
        self.sent, self.answer, self.retries = [], True, []

    def send(self, key, kind, recipient_id, role, payload, retry=False):
        self.retries.append((key, retry))
        if isinstance(self.answer, Exception):
            raise self.answer
        self.sent.append((kind, recipient_id, role, payload))
        return self.answer


@pytest.fixture
def notifications():
    return FakeNotifications()


def sent_after(dao, notifications):
    assert worker.send_notifications(dao, notifications, NOW) is True
    return notifications.sent


def booked(client, dao):
    checkout(client, startTime=START)
    send_webhook(client)
    worker.book_paid_sessions(dao, FakeSessions(), NOW)


def test_tutor_is_told_when_a_session_is_paid_and_booked(client, dao, notifications):
    booked(client, dao)
    worker.book_paid_sessions(dao, FakeSessions(), NOW)  # run again: nothing new

    assert sent_after(dao, notifications) == [("payment_received", "tutor-1", "tutor", {
        "amount": "€25.00", "session_date": "3 January", "session_time": "14:30"})]
    assert sent_after(dao, notifications) == [notifications.sent[0]]  # not sent twice


def test_a_session_that_could_not_be_booked_tells_the_student_about_the_refund(client, dao, provider, notifications):
    checkout(client, startTime=START)
    send_webhook(client)
    worker.book_paid_sessions(dao, FakeSessions(False), NOW)
    worker.make_refunds(dao, provider, NOW)

    assert sent_after(dao, notifications) == [("refund_issued", "student-1", "student", {
        "amount": "€25.00", "session_date": "3 January", "session_time": "14:30"})]


def test_a_cancelled_session_tells_the_student_about_the_refund(client, dao, provider, notifications):
    booked(client, dao)
    send_session_event(client, "session.cancelled", cancelledBy="tutor", cancelledAt=NOW.isoformat(),
                       startTime=START)
    worker.make_refunds(dao, provider, NOW)
    worker.make_refunds(dao, provider, NOW)

    kinds = [(kind, payload["amount"]) for kind, *_, payload in sent_after(dao, notifications)]
    assert kinds == [("payment_received", "€25.00"), ("refund_issued", "€25.00")]


def test_a_refund_less_the_cancellation_fee_says_what_was_refunded(client, dao, provider, notifications):
    booked(client, dao)
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {
        "status": "fee_refund_pending", "cancellationFee": {"total": 300}}})
    worker.make_refunds(dao, provider, NOW)

    assert sent_after(dao, notifications)[-1][3]["amount"] == "€22.00"


def test_no_refund_notification_when_the_fee_takes_it_all(client, dao, provider, notifications):
    booked(client, dao)
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {
        "status": "fee_refund_pending", "cancellationFee": {"total": 2500}}})
    worker.make_refunds(dao, provider, NOW)

    assert [kind for kind, *_ in sent_after(dao, notifications)] == ["payment_received"]


def test_partial_and_lower_price_refunds_each_tell_the_student(client, dao, provider, notifications):
    booked(client, dao)
    dao.reprice_down("session-1", 2000)
    worker.make_refunds(dao, provider, NOW)
    dao.reprice_down("session-1", 1500)
    worker.make_refunds(dao, provider, NOW)
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {
        "status": "partial_refund_pending", "refundAmount": 700}})
    worker.make_refunds(dao, provider, NOW)

    refunds = [payload["amount"] for kind, *_, payload in sent_after(dao, notifications) if kind == "refund_issued"]
    assert refunds == ["€5.00", "€5.00", "€7.00"]


def test_a_reschedule_updates_the_date_in_later_notifications(client, dao, provider, notifications):
    booked(client, dao)
    send_session_event(client, "session.cancelled", cancelledBy="tutor", cancelledAt=NOW.isoformat(),
                       startTime="2027-02-10T09:00:00+00:00")
    worker.make_refunds(dao, provider, NOW)

    assert sent_after(dao, notifications)[-1][3]["session_date"] == "10 February"


def test_tutor_is_told_about_a_tip_once(client, dao, notifications):
    booked(client, dao)
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {"sessionStatus": "completed"}})
    dao.start_checkout({"id": "tip-session-1", "tutorId": "tutor-1", "studentId": "student-1", "price": 500}, 0, NOW,
                       tip_for="session-1", start_time=START)
    send_webhook(client, event_id="evt_tip", payment_id="pi_tip", metadata={"sessionId": "tip-session-1"})
    send_webhook(client, event_id="evt_tip_2", payment_id="pi_tip_2", metadata={"sessionId": "tip-session-1"})

    tips = [n for n in sent_after(dao, notifications) if n[0] == "tip_received"]
    assert tips == [("tip_received", "tutor-1", "tutor", {
        "amount": "€5.00", "session_date": "3 January", "session_time": "14:30"})]


class PayoutProvider:
    def __init__(self, refuse=False):
        self.refuse = refuse

    def send_payout(self, payout, account_id):
        if self.refuse:
            from payments_svc.providers.PaymentProvider import ProviderError
            raise ProviderError("down")
        return "tr_1"


def pending_payout(dao):
    dao.payout_accounts.insert_one({"tutorId": "tutor-1", "accountId": "acct_1", "ready": True,
                                    "openPayoutId": "payout-1"})
    dao.payouts.insert_one({"id": "payout-1", "tutorId": "tutor-1", "status": "pending", "amount": 12345,
                            "sessionIds": []})


def test_tutor_is_told_when_a_payout_is_sent(dao, notifications):
    pending_payout(dao)
    worker.send_payouts(dao, PayoutProvider(), NOW)
    worker.send_payouts(dao, PayoutProvider(), NOW)

    assert sent_after(dao, notifications) == [("payout_sent", "tutor-1", "tutor", {"amount": "€123.45"})]


def test_a_failed_payout_is_not_told_about(dao, notifications):
    pending_payout(dao)
    worker.send_payouts(dao, PayoutProvider(refuse=True), NOW)
    assert sent_after(dao, notifications) == []


# Sending

def test_when_notification_svc_is_down_they_wait_for_the_next_round(client, dao, notifications):
    booked(client, dao)
    notifications.answer = NotificationsUnavailable("down")
    assert worker.send_notifications(dao, notifications, NOW) is False

    notifications.answer = True
    assert [kind for kind, *_ in sent_after(dao, notifications)] == ["payment_received"]
    # The first try may have been saved, so the dashboard is asked to check before sending again.
    assert notifications.retries == [("paid:session-1", False), ("paid:session-1", True)]


def test_a_refused_notification_is_not_tried_again(client, dao, notifications):
    booked(client, dao)
    notifications.answer = False
    sent_after(dao, notifications)
    notifications.answer = True
    notifications.sent.clear()

    assert sent_after(dao, notifications) == []
    assert dao.notifications.find_one({"key": "paid:session-1"})["status"] == "refused"


def test_without_notification_svc_set_up_they_are_dropped(client, dao):
    booked(client, dao)
    assert worker.send_notifications(dao, NotificationsClient(None, None), NOW) is True
    assert dao.notifications.find_one({"key": "paid:session-1"})["status"] == "not_sent"


def test_one_not_sent_within_a_day_is_dropped(client, dao, notifications):
    checkout(client, startTime=START)
    send_webhook(client)
    worker.book_paid_sessions(dao, FakeSessions(), NOW - timedelta(hours=25))

    assert sent_after(dao, notifications) == []
    assert dao.notifications.find_one({"key": "paid:session-1"})["status"] == "expired"


def test_sending_continues_after_restarting_part_way(client, dao, notifications):
    """A notification saved before a crash is sent, and saving it again changes nothing."""
    booked(client, dao)
    dao.queue_notification("paid:session-1", "payment_received", "someone-else", "tutor", {}, NOW)
    assert sent_after(dao, notifications)[0][1] == "tutor-1"


# Words

@pytest.mark.parametrize("cents, text", [(0, "€0.00"), (5, "€0.05"), (2500, "€25.00"), (123456, "€1,234.56")])
def test_euro(cents, text):
    assert euro(cents) == text


def test_dates_are_in_irish_time():
    assert session_when("2027-07-01T23:30:00+00:00") == {"session_date": "2 July", "session_time": "00:30"}
    assert session_when("2027-01-01T23:30:00+00:00") == {"session_date": "1 January", "session_time": "23:30"}
    assert session_when(None) == {}
    assert session_when("not a date") == {}


# The client, against a real server

class Recorder(BaseHTTPRequestHandler):
    status, requests = 201, []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Recorder.requests.append((self.path, self.headers["X-Service-Signature"], body))
        self.send_response(Recorder.status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    httpd = HTTPServer(("127.0.0.1", 0), Recorder)
    Recorder.status, Recorder.requests = 201, []
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def test_client_signs_for_the_dashboard(server):
    client = NotificationsClient(server, "notify-secret")
    assert client.send("payout:1", "payout_sent", "tutor-1", "tutor", {"amount": "€1.00"}, retry=True)
    path, signature, body = Recorder.requests[0]
    assert path == "/internal/notifications"
    assert signature == hmac.new(b"notify-secret", body, hashlib.sha256).hexdigest()
    assert json.loads(body) == {"key": "payout:1", "type": "payout_sent", "recipientId": "tutor-1", "role": "tutor",
                                "payload": {"amount": "€1.00"}, "retry": True}


def test_client_says_when_it_was_refused_or_should_try_again(server):
    client = NotificationsClient(server, "s")
    Recorder.status = 200  # an earlier try was saved
    assert client.send("k", "x", "u", "tutor", {}) is True
    Recorder.status = 400
    assert client.send("k", "x", "u", "tutor", {}) is False
    for status in (401, 500, 502):  # 401: the secrets don't match yet
        Recorder.status = status
        with pytest.raises(NotificationsUnavailable):
            client.send("k", "x", "u", "tutor", {})
    with pytest.raises(NotificationsUnavailable):
        NotificationsClient("http://127.0.0.1:9", "s").send("k", "x", "u", "tutor", {})
