"""Tipping a tutor after a session (YGPT-94). The platform takes no share of a tip."""
from datetime import datetime, timedelta, timezone

import pytest

from payments_svc import worker
from payments_svc.payout_policy import work_out_payout
from payments_svc.payouts import quote
from test_payments_svc import (  # noqa: F401 (fixtures)
    NOW, client, dao, dashboard_post, held_payment, payment, provider, send_session_event, send_webhook,
)


def tip(client, amount=500, student_id="student-1", session_id="session-1"):
    return dashboard_post(client, "/tips", {"sessionId": session_id, "studentId": student_id, "amount": amount})


def tip_record(dao):
    return dao.payments.find_one({"sessionId": "tip-session-1"}, {"_id": 0})


def completed(client, dao):
    held_payment(client, dao)
    send_session_event(client, "session.completed", endTime=NOW.isoformat())


def pay_tip(client, event_id="evt_tip", payment_id="pi_tip"):
    return send_webhook(client, event_id=event_id, payment_id=payment_id, metadata={"sessionId": "tip-session-1"})


def test_a_tip_is_paid_through_its_own_checkout(client, dao, provider):
    completed(client, dao)
    response = tip(client)
    assert response.json == {"url": "https://pay.test/1"}
    session_id, attempt, amount, success_url, _ = provider.checkouts[-1]
    assert (session_id, attempt, amount) == ("tip-session-1", 1, 500)
    assert success_url == "http://site.test/dashboard?tipped=session-1"
    record = tip_record(dao)
    assert (record["kind"], record["tipFor"], record["tutorId"], record["platformPercent"]) == ("tip", "session-1", "tutor-1", 0)
    assert tip(client).json == {"url": "https://pay.test/1"}  # asking again continues it


def test_changing_the_amount_starts_a_new_checkout(client, dao, provider):
    completed(client, dao)
    tip(client, 500)
    assert tip(client, 1000).json == {"url": "https://pay.test/2"}
    assert provider.checkouts[-1][:3] == ("tip-session-1", 2, 1000)


def test_a_paid_tip_is_due_to_the_tutor_straight_away(client, dao):
    completed(client, dao)
    tip(client)
    pay_tip(client)
    record = tip_record(dao)
    assert (record["status"], record["providerPaymentId"]) == ("payout_due", "pi_tip")
    assert record["disputeEndsAt"] == record["paidAt"]  # no dispute period
    assert payment(dao)["status"] == "held"  # the session's own payment is unchanged
    assert tip(client).status_code == 409
    # A second payment for the same tip is refunded, like a session's.
    pay_tip(client, "evt_tip_2", "pi_tip_2")
    assert tip_record(dao)["duplicatePayments"] == ["pi_tip_2"]


def test_the_dashboard_sees_the_tip_with_the_session(client, dao):
    completed(client, dao)
    found = dashboard_post(client, "/payments/lookup", {"sessionIds": ["session-1"]}).json["payments"]
    assert found["session-1"]["tip"] is None
    tip(client)
    pay_tip(client)
    found = dashboard_post(client, "/payments/lookup", {"sessionIds": ["session-1"]}).json["payments"]
    assert list(found) == ["session-1"]
    assert found["session-1"]["tip"] == {"amount": 500, "status": "payout_due"}


@pytest.mark.parametrize("amount", [99, 10_001, 5.5, "500", None, True])
def test_tips_must_be_from_1_to_100_euro(client, dao, amount):
    completed(client, dao)
    assert tip(client, amount).status_code == 400
    assert tip(client, 100).status_code == 200
    assert tip(client, 10_000).status_code == 200


def test_only_the_student_of_a_completed_session_can_tip(client, dao):
    held_payment(client, dao)
    assert tip(client).status_code == 409  # not completed yet
    send_session_event(client, "session.completed", endTime=NOW.isoformat())
    assert tip(client, student_id="tutor-1").status_code == 409
    assert tip(client, session_id="other").status_code == 409
    assert tip(client).status_code == 200


@pytest.mark.parametrize("status", ["refund_pending", "refunded", "complaint_review", "disputed"])
def test_no_tip_after_a_refund_or_during_a_dispute(client, dao, status):
    completed(client, dao)
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {"status": status}})
    assert tip(client).status_code == 409


def test_tips_need_the_dashboard_signature(client):
    assert dashboard_post(client, "/tips", {"sessionId": "session-1", "studentId": "s", "amount": 500},
                          secret="wrong").status_code == 401


def test_the_platform_takes_nothing_from_a_tip():
    session = {"amount": 2500, "cardFee": 77, "platformPercent": 15}
    tip = {"kind": "tip", "amount": 500, "cardFee": 33, "platformPercent": 0}
    alone = work_out_payout([session], 0, automatic=False)
    both = work_out_payout([session, tip], 0, automatic=False)
    assert (both["sessions"], both["tips"], both["charged"]) == (1, 500, 3000)
    assert both["platformShare"] == alone["platformShare"]
    # The tutor gets the tip less its card fee. The payout fee is charged once, on the whole payout.
    assert both["amount"] - alone["amount"] == 500 - 33 - (both["payoutFee"] - alone["payoutFee"])
    only_tip = work_out_payout([tip], 246, automatic=True)
    assert only_tip["platformShare"] == 0
    assert only_tip["charged"] == sum(only_tip[name] for name in ("cardFees", "accountFee", "payoutFee", "platformShare", "amount"))


def test_a_tip_goes_into_the_next_payout(client, dao, provider):
    completed(client, dao)
    tip(client)
    pay_tip(client)
    dao.save_card_fee("tip-session-1", 33, NOW - timedelta(days=1))
    # The tip was paid at the real time, after NOW.
    payments, money = quote(dao, "tutor-1", datetime.now(timezone.utc) + timedelta(minutes=1))
    assert [p["sessionId"] for p in payments] == ["tip-session-1"]  # the session is still in its dispute period
    assert (money["tips"], money["platformShare"]) == (500, 0)
    # A refund of the session does not take the tip back.
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {"status": "refund_pending"}})
    worker.make_refunds(dao, provider, NOW)
    assert tip_record(dao)["status"] == "payout_due"
