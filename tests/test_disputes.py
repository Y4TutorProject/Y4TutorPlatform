"""Holding a payment while an admin decides a complaint or a disputed refund (YGPT-93)."""
import json
from datetime import timedelta

import pytest

from payments_svc import worker
from payments_svc.payouts import quote
from test_payments_svc import (  # noqa: F401 (fixtures)
    EVENTS_SECRET, LATE, NOW, cancel, client, dao, held_payment, payment, provider, send_session_event, sign,
)

MODERATION_SECRET = "moderation-secret"


@pytest.fixture(autouse=True)
def moderation_secret(client):
    client.application.config["MODERATION_SHARED_SECRET"] = MODERATION_SECRET


def moderation_post(client, path, payload, secret=MODERATION_SECRET):
    body = json.dumps(payload).encode()
    return client.post(path, data=body, content_type="application/json",
                       headers={"X-Moderation-Signature": sign(secret, body)})


def open_dispute(client, user_id="student-1", ticket_id="t1"):
    return moderation_post(client, "/internal/disputes", {"sessionId": "session-1", "userId": user_id, "ticketId": ticket_id})


def resolve(client, outcome, refund_amount=None, ticket_id="t1"):
    return moderation_post(client, "/internal/disputes/resolve", {
        "sessionId": "session-1", "ticketId": ticket_id, "outcome": outcome, "refundAmount": refund_amount})


def answer(client, accept, ticket_id="t1"):
    return moderation_post(client, "/internal/complaints/answer", {"sessionId": "session-1", "ticketId": ticket_id, "accept": accept})


def with_admins(client):
    """A complaint the tutor rejected, so it waits for an admin."""
    assert open_dispute(client).status_code == 200
    assert answer(client, False).status_code == 200


def completed(client, dao, ends_in=timedelta(hours=12)):
    """A completed session still in its dispute period."""
    held_payment(client, dao)
    send_session_event(client, "session.completed", endTime=(NOW + ends_in - timedelta(hours=24)).isoformat())


# Opening

def test_a_student_complains_during_the_dispute_period(client, dao):
    held_payment(client, dao)
    assert open_dispute(client).status_code == 409  # the session has not finished
    send_session_event(client, "session.completed", endTime=NOW.isoformat())
    assert open_dispute(client, "tutor-1").status_code == 409  # only the student complains
    opened = open_dispute(client).json
    answer_by = opened.pop("answerBy")
    assert opened == {"sessionId": "session-1", "tutorId": "tutor-1", "studentId": "student-1", "amount": 2500,
                      "disputeKind": "complaint", "disputeTicketId": "t1"}
    assert payment(dao)["status"] == "complaint_review"
    assert answer_by == payment(dao)["complaintReviewEndsAt"] > NOW.isoformat()
    # Asking again returns the same ticket, so a lost reply does not leave the payment without one.
    assert open_dispute(client, ticket_id="t2").json["disputeTicketId"] == "t1"
    assert open_dispute(client, "someone-else", "t3").status_code == 409


def test_the_payment_is_frozen(client, dao, provider):
    completed(client, dao)
    open_dispute(client)
    for status in ("complaint_review", "disputed"):
        later = NOW + timedelta(hours=1)
        dao.end_dispute_periods(later)
        worker.make_refunds(dao, provider, later)
        assert payment(dao)["status"] == status
        assert provider.refunds == []
        assert quote(dao, "tutor-1", later)[1] is None
        answer(client, False)


def test_no_complaint_after_the_dispute_period(client, dao):
    completed(client, dao, ends_in=-timedelta(minutes=1))
    assert open_dispute(client).status_code == 409


def test_a_tutor_disputes_a_late_cancellation_refund(client, dao, provider):
    held_payment(client, dao)
    cancel(client, "student", LATE)
    assert open_dispute(client).status_code == 409  # the student cannot
    assert open_dispute(client, "tutor-1").json["disputeKind"] == "refund_dispute"
    worker.make_refunds(dao, provider, NOW + timedelta(days=30))  # the tutor's 24 hours to answer do not run out
    assert (payment(dao)["status"], provider.refunds) == ("disputed", [])


@pytest.mark.parametrize("path", ["/internal/disputes", "/internal/complaints/answer", "/internal/disputes/resolve"])
def test_only_moderation_can_change_disputes(client, path):
    assert moderation_post(client, path, {}, secret="wrong").status_code == 401
    assert moderation_post(client, path, {}).status_code == 400
    client.application.config["MODERATION_SHARED_SECRET"] = None
    assert moderation_post(client, path, {}).status_code == 401


# The tutor's answer

def test_tutor_accepts_and_the_student_is_refunded(client, dao, provider):
    completed(client, dao)
    assert answer(client, True).status_code == 409  # no complaint yet
    open_dispute(client)
    assert answer(client, True, ticket_id="other").status_code == 409
    assert answer(client, True).json == {"accepted": True}
    assert answer(client, True).status_code == 200  # repeating is safe
    assert answer(client, False).status_code == 409  # but cannot change
    worker.make_refunds(dao, provider, NOW)
    assert (payment(dao)["status"], payment(dao)["refundReason"], provider.refunds) == ("refunded", "complaint_accepted", ["pi_1"])


def test_tutor_rejects_and_an_admin_decides(client, dao):
    completed(client, dao)
    with_admins(client)
    assert answer(client, False).status_code == 200
    assert answer(client, True).status_code == 409
    assert payment(dao)["status"] == "disputed"


class FakeModeration:
    def __init__(self):
        self.closed, self.down = [], False

    def complaint_unanswered(self, ticket_id):
        if self.down:
            raise worker.ModerationUnavailable("down")
        self.closed.append(ticket_id)


def test_no_answer_in_24_hours_refunds_the_student(client, dao, provider):
    completed(client, dao)
    open_dispute(client)
    moderation = FakeModeration()
    assert worker.close_unanswered_complaints(dao, moderation, NOW + timedelta(hours=23))
    assert payment(dao)["status"] == "complaint_review"
    moderation.down = True
    assert worker.close_unanswered_complaints(dao, moderation, NOW + timedelta(hours=25)) is False
    assert payment(dao)["status"] == "complaint_review"  # the ticket must close first
    moderation.down = False
    worker.close_unanswered_complaints(dao, moderation, NOW + timedelta(hours=25))
    assert moderation.closed == ["t1"]
    worker.make_refunds(dao, provider, NOW)
    assert (payment(dao)["status"], payment(dao)["refundReason"]) == ("refunded", "complaint_unanswered")
    assert answer(client, True).status_code == 409


# Resolving

def test_refund_in_full(client, dao, provider):
    completed(client, dao)
    with_admins(client)
    assert resolve(client, "refund").status_code == 200
    worker.make_refunds(dao, provider, NOW)
    saved = payment(dao)
    assert (saved["status"], saved["refundReason"], provider.refunds) == ("refunded", "dispute", ["pi_1"])
    assert saved["disputeDecision"]["outcome"] == "refund"


def test_partial_refund_pays_the_tutor_the_rest(client, dao, provider):
    completed(client, dao)
    dao.save_card_fee("session-1", 77, NOW - timedelta(days=1))
    with_admins(client)
    for bad in (0, 2500, 2501, "1000", None):
        assert resolve(client, "partial_refund", bad).status_code == 400
    assert resolve(client, "partial_refund", 1000).json == {"outcome": "partial_refund", "refundAmount": 1000}
    provider.down = True
    assert worker.make_refunds(dao, provider, NOW) is False
    assert payment(dao)["status"] == "partial_refund_pending"
    provider.down = False
    worker.make_refunds(dao, provider, NOW)
    assert provider.refunds == [("pi_1", 1000)]
    saved = payment(dao)
    assert (saved["status"], saved["refundedAmount"]) == ("payout_due", 1000)
    # The tutor is paid straight away from what is left: €15.00 less the card fee, then the split.
    assert quote(dao, "tutor-1", NOW + timedelta(seconds=1))[1]["charged"] == 1500


def test_pay_the_tutor_straight_away(client, dao):
    completed(client, dao)
    with_admins(client)
    assert resolve(client, "pay_tutor", 999).json == {"outcome": "pay_tutor", "refundAmount": None}
    saved = payment(dao)
    assert saved["status"] == "payout_due"
    assert saved["disputeEndsAt"] <= (NOW + timedelta(minutes=5)).isoformat()


def test_a_disputed_refund_can_be_decided_for_the_tutor(client, dao):
    held_payment(client, dao)
    cancel(client, "student", LATE)
    open_dispute(client, "tutor-1")
    resolve(client, "pay_tutor")
    assert payment(dao)["status"] == "payout_due"


def test_resolving_again_is_safe_but_cannot_change_the_decision(client, dao):
    completed(client, dao)
    assert resolve(client, "refund").status_code == 409  # nothing is disputed
    open_dispute(client)
    assert resolve(client, "refund").status_code == 409  # still with the tutor
    answer(client, False)
    assert resolve(client, "refund", ticket_id="other").status_code == 409
    assert resolve(client, "refund").status_code == 200
    assert resolve(client, "refund").status_code == 200
    assert resolve(client, "pay_tutor").status_code == 409
    assert payment(dao)["status"] == "refund_pending"


def test_the_card_fee_is_known_for_held_disputes(client, dao):
    completed(client, dao)
    open_dispute(client)
    assert [p["sessionId"] for p in dao.list_missing_card_fees()] == ["session-1"]
