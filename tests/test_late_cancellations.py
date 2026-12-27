"""Late cancellations the tutor can dispute, and reschedules at a new price (decision 036)."""
import json
from datetime import timedelta

import pytest

from payments_svc import worker
from payments_svc.refund_watch import history
from payments_svc.sessions_client import SessionsUnavailable
from test_disputes import moderation_post, open_dispute, resolve  # noqa: F401
from test_payments_svc import (  # noqa: F401 (fixtures)
    LATE, NOW, FakeSessions, cancel, client, dao, dashboard_post, held_payment, paid_weeks_ago, payment, provider,
    send_session_event, send_webhook,
)


@pytest.fixture(autouse=True)
def moderation_secret(client):
    client.application.config["MODERATION_SHARED_SECRET"] = "moderation-secret"


def late_cancellation(client, dao):
    held_payment(client, dao)
    paid_weeks_ago(dao)
    cancel(client, "student", LATE)
    assert payment(dao)["status"] == "refund_review"


def let_go(client, tutor_id="tutor-1"):
    return dashboard_post(client, "/refund-reviews", {"sessionId": "session-1", "tutorId": tutor_id, "accept": True})


# The tutor's choice

def test_if_the_tutor_does_nothing_the_late_fee_is_kept(client, dao, provider):
    late_cancellation(client, dao)
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == []  # the tutor has 24 hours
    worker.make_refunds(dao, provider, NOW + timedelta(hours=25))
    assert provider.refunds == [("pi_1", 2500 - 575)]
    assert payment(dao)["cancellation"] == {"by": "student", "late": True}


def test_the_tutor_lets_it_go_so_only_the_fixed_fee_is_kept(client, dao, provider):
    late_cancellation(client, dao)
    assert let_go(client, "tutor-2").status_code == 409
    assert let_go(client).json == {"status": "fee_refund_pending"}
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == [("pi_1", 2300)]
    assert payment(dao)["cancellationFee"]["waivedByTutor"] is True
    assert let_go(client).status_code == 409


def test_early_cancellations_and_the_cooling_off_period_are_not_reviewed(client, dao):
    held_payment(client, dao)
    cancel(client, "student", LATE)  # paid just now, so within 14 days
    assert payment(dao)["status"] == "refund_pending"
    assert open_dispute(client, "tutor-1").status_code == 409


# The tutor disputes, and an admin decides

def test_a_disputed_late_cancellation_is_held_for_an_admin(client, dao, provider):
    late_cancellation(client, dao)
    assert open_dispute(client).status_code == 409  # not the student
    assert open_dispute(client, "tutor-1").json["disputeKind"] == "refund_dispute"
    worker.make_refunds(dao, provider, NOW + timedelta(days=30))
    assert (payment(dao)["status"], provider.refunds) == ("disputed", [])


def test_refunding_after_a_dispute_keeps_the_late_fee(client, dao, provider):
    late_cancellation(client, dao)
    open_dispute(client, "tutor-1")
    assert resolve(client, "refund").status_code == 200
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == [("pi_1", 1925)]


@pytest.mark.parametrize("refund, status", [(1249, 400), (2500, 400), (1250, 200), (2000, 200)])
def test_the_tutor_gets_at_most_half(client, dao, provider, refund, status):
    late_cancellation(client, dao)
    open_dispute(client, "tutor-1")
    assert resolve(client, "partial_refund", refund).status_code == status
    if status == 200:
        worker.make_refunds(dao, provider, NOW)
        assert (provider.refunds, payment(dao)["status"]) == ([("pi_1", refund)], "payout_due")


def test_the_tutor_cannot_be_paid_in_full_for_a_late_cancellation(client, dao):
    late_cancellation(client, dao)
    open_dispute(client, "tutor-1")
    assert resolve(client, "pay_tutor").status_code == 400


# History

def test_late_cancellations_are_counted_for_both_roles():
    payments = [
        {"sessionId": "a", "studentId": "s1", "tutorId": "t1", "amount": 2500, "status": "refunded",
         "providerPaymentId": "pi_a", "cancellation": {"by": "tutor", "late": True}},
        {"sessionId": "b", "studentId": "s1", "tutorId": "t1", "amount": 2500, "status": "refunded",
         "providerPaymentId": "pi_b", "cancellation": {"by": "student", "late": True}},
        {"sessionId": "c", "studentId": "s1", "tutorId": "t1", "amount": 2500, "status": "refunded",
         "providerPaymentId": "pi_c", "cancellation": {"by": "student", "late": False}},
    ]
    since = (NOW - timedelta(days=30)).isoformat()
    assert history(payments, "t1", NOW.isoformat())["asTutor"]["lateCancellations"] == 1
    assert history(payments, "s1", since)["asStudent"]["lateCancellations"] == 1


def test_tutor_cancellations_are_saved(client, dao):
    held_payment(client, dao)
    cancel(client, "tutor", LATE)
    assert payment(dao)["cancellation"] == {"by": "tutor", "late": True}


# A reschedule at a new price

class MovingSessions(FakeSessions):
    def __init__(self, moves=True):
        super().__init__()
        self.moves, self.moved = moves, []

    def reschedule_paid(self, session_id, at, price):
        if isinstance(self.moves, Exception):
            raise self.moves
        self.moved.append((session_id, at, price))
        return self.moves


AT = "2026-12-27T10:00:00+00:00"
REPRICE = f"reprice-session-1-{AT}"


def pay_more(client, price=3000, **changes):
    return dashboard_post(client, "/reschedule-checkouts",
                          {"sessionId": "session-1", "studentId": "student-1", "at": AT, "price": price, **changes})


def test_a_higher_price_replaces_the_first_payment_once_the_session_moves(client, dao, provider):
    held_payment(client, dao)
    paid_at = payment(dao)["paidAt"]
    assert pay_more(client).json["url"].startswith("https://pay.test/")
    assert send_webhook(client, event_id="evt_2", payment_id="pi_2", metadata={"sessionId": REPRICE}).status_code == 200
    sessions = MovingSessions()
    assert worker.apply_reprices(dao, sessions) is True
    assert sessions.moved == [("session-1", AT, 3000)]
    main = payment(dao)
    assert (main["providerPaymentId"], main["amount"], main["paidAt"], main["status"]) == ("pi_2", 3000, paid_at, "held")
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == ["pi_1"]  # the first payment
    assert dao.payments.find_one({"sessionId": REPRICE})["status"] == "merged"
    looked_up = dashboard_post(client, "/payments/lookup", {"sessionIds": ["session-1"]}).json["payments"]["session-1"]
    assert looked_up["reprice"] == {"amount": 3000, "status": "merged", "repriceAt": AT}


def test_the_new_payment_is_refunded_if_the_session_cannot_move(client, dao, provider):
    held_payment(client, dao)
    pay_more(client)
    send_webhook(client, event_id="evt_2", payment_id="pi_2", metadata={"sessionId": REPRICE})
    down = MovingSessions(SessionsUnavailable("down"))
    assert worker.apply_reprices(dao, down) is False
    worker.apply_reprices(dao, MovingSessions(False))
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == ["pi_2"]
    assert (payment(dao)["providerPaymentId"], payment(dao)["amount"]) == ("pi_1", 2500)


@pytest.mark.parametrize("changes", [{"price": 2500}, {"price": 2000}, {"studentId": "someone-else"}])
def test_only_a_higher_price_for_a_held_session_is_paid_for(client, dao, changes):
    held_payment(client, dao)
    assert pay_more(client, **changes).status_code == 409


def test_a_lower_price_refunds_the_difference(client, dao, provider):
    held_payment(client, dao)
    send_session_event(client, "session.repriced", price=2000)
    send_session_event(client, "session.repriced", price=2000)  # sent twice
    worker.make_refunds(dao, provider, NOW)
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == [("pi_1", 500)]
    assert (payment(dao)["amount"], payment(dao)["status"]) == (2000, "held")


def test_reprice_payments_are_not_counted_as_sessions():
    payments = [{"sessionId": "a", "studentId": "s1", "tutorId": "t1", "amount": 2500, "status": "held", "providerPaymentId": "pi_a"},
                {"sessionId": "reprice-a-x", "kind": "reprice", "studentId": "s1", "tutorId": "t1", "amount": 3000,
                 "status": "refunded", "refundReason": "reschedule_not_applied", "refundedAt": NOW.isoformat(),
                 "providerPaymentId": "pi_b"}]
    student = history(payments, "s1", NOW.isoformat())["asStudent"]
    assert (student["paidSessions"], student["refunds"]) == (1, 0)


def test_the_webhook_marks_a_reprice_paid_without_booking(client, dao):
    held_payment(client, dao)
    pay_more(client)
    send_webhook(client, event_id="evt_2", payment_id="pi_2", metadata={"sessionId": REPRICE})
    assert dao.payments.find_one({"sessionId": REPRICE})["status"] == "reprice_paid"
    assert json.dumps(payment(dao)["providerPaymentId"]) == '"pi_1"'
