"""Chargebacks: a student's bank takes a payment back (YGPT-147)."""
import json
import time

import pytest

from payments_svc.payout_policy import work_out_payout
from payments_svc.payouts import quote, start_payout, summary
from test_payments_svc import (  # noqa: F401 (fixtures)
    WEBHOOK_SECRET, client, dao, held_payment, payment, sign,
)
from test_payouts import NOW, PayoutProvider, due, sign_up


@pytest.fixture
def provider():
    return PayoutProvider()


def chargeback(client, event_type="charge.dispute.created", status="needs_response", event_id=None,
               payment_id="pi_1", amount=2500, dispute_id="dp_1"):
    dispute = {"id": dispute_id, "object": "dispute", "payment_intent": payment_id, "amount": amount,
               "reason": "fraudulent", "status": status}
    body = json.dumps({"id": event_id or f"evt_{event_type}_{status}", "object": "event", "type": event_type,
                       "data": {"object": dispute}}).encode()
    sent_at = str(int(time.time()))
    signature = sign(WEBHOOK_SECRET, f"{sent_at}.".encode() + body)
    return client.post("/webhooks/stripe", data=body, headers={"Stripe-Signature": f"t={sent_at},v1={signature}"})


def closed(client, status, **changes):
    return chargeback(client, "charge.dispute.closed", status, **changes)


def alerts(dao):
    return list(dao.refund_alerts.find({}, {"_id": 0}))


# Opening

def test_a_chargeback_holds_the_payment_and_flags_the_student(client, dao):
    held_payment(client, dao)
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {"collegeId": "college-1"}})
    assert chargeback(client).status_code == 200
    found = payment(dao)
    assert found["status"] == "chargeback"
    assert {key: found["chargeback"][key] for key in ("id", "amount", "reason", "status", "statusBefore", "paidOut")} == {
        "id": "dp_1", "amount": 2500, "reason": "fraudulent", "status": "open", "statusBefore": "held", "paidOut": False}
    [alert] = alerts(dao)
    assert (alert["kind"], alert["people"], alert["collegeId"], alert["sent"]) == (
        "chargeback", ["student-1", "tutor-1"], "college-1", False)
    assert alert["chargeback"] == {"amount": 2500, "reason": "fraudulent", "tip": False, "paidOut": False}
    # Stripe sending it again changes nothing.
    chargeback(client, event_id="evt_again")
    assert len(alerts(dao)) == 1
    assert payment(dao)["chargeback"]["openedAt"] == found["chargeback"]["openedAt"]


def test_a_chargeback_before_its_payment_is_sent_again_later(client, dao):
    # Stripe repeats an event it did not get a 2xx for, so it is not lost.
    assert chargeback(client, payment_id="pi_1").status_code == 409
    assert alerts(dao) == []
    held_payment(client, dao)
    assert chargeback(client, payment_id="pi_1").status_code == 200
    assert payment(dao)["status"] == "chargeback"


def test_a_payment_already_being_refunded_keeps_its_status(client, dao):
    held_payment(client, dao)
    dao.payments.update_one({"sessionId": "session-1"}, {"$set": {"status": "refund_pending"}})
    chargeback(client)
    assert (payment(dao)["status"], payment(dao)["chargeback"]["status"]) == ("refund_pending", "open")


def test_a_chargeback_is_shown_to_the_dashboard(client, dao):
    from test_payments_svc import dashboard_post
    held_payment(client, dao)
    chargeback(client)
    found = dashboard_post(client, "/payments/lookup", {"sessionIds": ["session-1"]}).json["payments"]["session-1"]
    assert (found["status"], found["chargebackStatus"]) == ("chargeback", "open")
    assert "chargeback" not in found  # no bank details


# The bank decides

def test_winning_releases_the_payment(client, dao):
    held_payment(client, dao)
    chargeback(client)
    closed(client, "won")
    assert (payment(dao)["status"], payment(dao)["chargeback"]["status"]) == ("held", "won")
    closed(client, "lost", event_id="evt_late")  # already closed
    assert payment(dao)["status"] == "held"


def test_a_dropped_inquiry_counts_as_won(client, dao):
    held_payment(client, dao)
    chargeback(client)
    closed(client, "warning_closed")
    assert payment(dao)["status"] == "held"


def test_losing_before_the_payout_means_the_tutor_is_not_paid(client, dao):
    held_payment(client, dao)
    chargeback(client)
    closed(client, "lost")
    assert payment(dao)["status"] == "charged_back"
    assert dao.outstanding_debt("tutor-1") == 0


def test_losing_after_the_payout_comes_off_the_next_ones(dao):
    sign_up(dao)
    due(dao, "s1", providerPaymentId="pi_old", status="paid_out")
    dao.chargeback_opened("pi_old", "dp_1", 2500, "fraudulent", NOW)
    assert dao.payments.find_one({"sessionId": "s1"})["chargeback"]["paidOut"] is True
    dao.chargeback_closed("dp_1", False, NOW)
    # What the tutor was paid for it: (2500 - 77) less the platform's 15%.
    assert dao.outstanding_debt("tutor-1") == (2500 - 77) * 85 // 100 == 2059
    due(dao, "s2")
    payments, money = quote(dao, "tutor-1", NOW)
    before = work_out_payout(payments, 246, automatic=False)
    assert money["owedBack"] == before["amount"] and money["amount"] == 0  # all of it goes to the debt
    payout = start_payout(dao, "tutor-1", NOW)
    assert (payout["status"], payout["amount"]) == ("sent", 0)  # nothing to transfer
    assert dao.payments.find_one({"sessionId": "s2"})["status"] == "paid_out"
    assert dao.outstanding_debt("tutor-1") == 2059 - money["owedBack"]
    assert summary(dao, "tutor-1", dao.get_account("tutor-1"), NOW)["owed"] == 2059 - money["owedBack"]
    # The rest comes off the payout after.
    due(dao, "s3", amount=10_000)
    due(dao, "s4", amount=10_000)
    later = start_payout(dao, "tutor-1", NOW)
    assert later["owedBack"] == 2059 - money["owedBack"]
    assert later["status"] == "pending" and later["amount"] > 0
    assert dao.outstanding_debt("tutor-1") == 0


def test_a_payment_in_a_payout_being_sent_counts_as_paid(dao):
    sign_up(dao)
    due(dao, "s1", providerPaymentId="pi_1")
    payout = start_payout(dao, "tutor-1", NOW)
    assert payout["status"] == "pending"
    dao.chargeback_opened("pi_1", "dp_1", 2500, "fraudulent", NOW)
    assert dao.payments.find_one({"sessionId": "s1"})["chargeback"]["paidOut"] is True
    dao.chargeback_closed("dp_1", True, NOW)
    assert dao.payments.find_one({"sessionId": "s1"})["status"] == "paid_out"


def test_a_chargeback_on_a_tip(dao):
    due(dao, "tip-s1", providerPaymentId="pi_tip", kind="tip", tipFor="s1", amount=500, cardFee=33, platformPercent=0,
        status="paid_out")
    dao.chargeback_opened("pi_tip", "dp_tip", 500, "fraudulent", NOW)
    dao.chargeback_closed("dp_tip", False, NOW)
    assert dao.outstanding_debt("tutor-1") == 467  # all of the tip less its card fee


def test_owed_money_never_makes_a_payout_negative():
    session = {"amount": 2500, "cardFee": 77, "platformPercent": 15}
    money = work_out_payout([session], 0, automatic=True, owed=1_000_000)
    assert money["amount"] == 0
    assert money["charged"] == sum(money[name] for name in (
        "cardFees", "accountFee", "payoutFee", "platformShare", "owedBack", "amount"))
