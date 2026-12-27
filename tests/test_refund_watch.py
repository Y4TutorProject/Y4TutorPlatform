"""Automatic tickets about frequent refunds, and each person's refund history for admins (YGPT-93)."""
import json
from datetime import timedelta

import pytest

from payments_svc import worker
from payments_svc.refund_watch import alerts_due, history, refund_events
from test_payments_svc import (  # noqa: F401 (fixtures)
    NOW, PROPOSAL, client, dao, dashboard_post, provider, sign,
)

SECRET = "moderation-secret"


def refunded(session_id, student="s1", tutor="t1", at=NOW, reason="cancelled", **changes):
    return {"sessionId": session_id, "studentId": student, "tutorId": tutor, "amount": 2500, "status": "refunded",
            "refundReason": reason, "refundedAt": at.isoformat(), "providerPaymentId": f"pi_{session_id}",
            "collegeId": "c1", **changes}


def events(*payments):
    return [event for payment in payments for event in refund_events(payment)]


# What counts

def test_refunds_partial_refunds_and_chargebacks_count():
    partial = refunded("b", status="payout_due", refundedAmount=1000)
    charged = {**refunded("c", status="chargeback"), "refundedAt": None,
               "chargeback": {"openedAt": NOW.isoformat(), "amount": 2500}}
    found = events(refunded("a"), partial, charged, {**refunded("tip-d"), "tipFor": "d", "status": "refunded"})
    assert [(e["sessionId"], e["reason"], e["amount"]) for e in found] == [
        ("a", "cancelled", 2500), ("b", "partial_refund", 1000), ("c", "chargeback", 2500), ("d", "cancelled", 2500)]


def test_a_session_that_could_not_be_booked_does_not_count():
    assert events(refunded("a", reason="not_booked")) == []


# Alerts

def test_two_refunds_between_the_same_pair_raise_one_alert():
    [alert] = alerts_due(events(refunded("a"), refunded("b")))
    assert alert == {"key": "pair-s1-t1", "kind": "pair", "people": ["s1", "t1"], "count": 2,
                     "sessionIds": ["a", "b"], "collegeId": "c1"}


def test_three_refunds_for_one_person_with_different_partners():
    found = alerts_due(events(refunded("a", tutor="t1"), refunded("b", tutor="t2"), refunded("c", tutor="t3")))
    assert [(a["kind"], a["people"], a["count"]) for a in found] == [("person", ["s1"], 3)]


def test_a_person_alert_is_not_repeated_by_a_pair_alert():
    # All three are with the same tutor, so the pair alert covers both people.
    found = alerts_due(events(refunded("a"), refunded("b"), refunded("c")))
    assert [a["kind"] for a in found] == ["pair"]
    # A fourth refund with someone else makes the student's own pattern worth a look.
    found = alerts_due(events(refunded("a"), refunded("b"), refunded("c", tutor="t2")))
    assert sorted(a["key"] for a in found) == ["pair-s1-t1", "person-s1"]


def test_under_the_limits_nothing_is_raised():
    assert alerts_due(events(refunded("a", tutor="t1"), refunded("b", tutor="t2"))) == []


class FakeModeration:
    def __init__(self):
        self.alerts, self.down = [], False

    def refund_alert(self, alert):
        if self.down:
            raise worker.ModerationUnavailable("down")
        self.alerts.append(alert)


def test_the_worker_sends_each_alert_once_in_30_days(dao):
    dao.payments.insert_many([refunded("a"), refunded("b"), refunded("old", at=NOW - timedelta(days=40))])
    moderation = FakeModeration()
    moderation.down = True
    assert worker.watch_refunds(dao, moderation, NOW) is False
    moderation.down = False
    assert worker.watch_refunds(dao, moderation, NOW)
    [sent] = moderation.alerts
    assert (sent["kind"], sent["sessionIds"], sent["collegeId"]) == ("pair", ["a", "b"], "c1")
    worker.watch_refunds(dao, moderation, NOW + timedelta(days=1))
    assert len(moderation.alerts) == 1
    worker.watch_refunds(dao, moderation, NOW + timedelta(days=29))  # "a" and "b" are still within 30 days of then
    assert len(moderation.alerts) == 1
    dao.payments.insert_many([refunded("c", at=NOW + timedelta(days=31)), refunded("d", at=NOW + timedelta(days=31))])
    worker.watch_refunds(dao, moderation, NOW + timedelta(days=31))
    assert [a["sessionIds"] for a in moderation.alerts] == [["a", "b"], ["c", "d"]]


# History

def test_history_for_each_role():
    payments = [
        {**refunded("a", reason="complaint_accepted"), "disputeKind": "complaint"},
        {**refunded("b", student="t1", tutor="x"), "status": "refunded"},
        {"sessionId": "c", "studentId": "s1", "tutorId": "t1", "amount": 2500, "status": "paid_out",
         "providerPaymentId": "pi_c"},
        {**refunded("d", status="charged_back"), "refundedAt": None,
         "chargeback": {"openedAt": (NOW - timedelta(days=40)).isoformat(), "amount": 2500}},
    ]
    since = (NOW - timedelta(days=30)).isoformat()
    student = history(payments, "s1", since)
    assert student["asStudent"] == {"paidSessions": 3, "refunds": 1, "refundedTotal": 2500, "complaints": 1,
                                    "refundDisputes": 0, "chargebacks": 1, "last30Days": 1, "lateCancellations": 0}
    assert student["flagged"] is True
    assert [(r["sessionId"], r["reason"]) for r in student["recent"]] == [("a", "complaint_accepted"), ("d", "chargeback")]
    tutor = history(payments, "t1", since)
    assert (tutor["asTutor"]["refunds"], tutor["asStudent"]["refunds"], tutor["flagged"]) == (1, 1, False)
    assert {r["role"] for r in tutor["recent"]} == {"student", "tutor"}


def signed(client, payload, secret=SECRET):
    body = json.dumps(payload).encode()
    return client.post("/internal/refund-history", data=body, content_type="application/json",
                       headers={"X-Moderation-Signature": sign(secret, body)})


def test_moderation_reads_the_history(client, dao):
    client.application.config["MODERATION_SHARED_SECRET"] = SECRET
    dao.payments.insert_one(refunded("a"))
    assert signed(client, {"userIds": ["s1"]}, secret="wrong").status_code == 401
    for bad in ([], "s1", [1], ["x"] * 11):
        assert signed(client, {"userIds": bad}).status_code == 400
    [found] = signed(client, {"userIds": ["s1"]}).json["people"]
    assert (found["userId"], found["asStudent"]["refunds"], found["asTutor"]["refunds"]) == ("s1", 1, 0)


def test_the_students_college_is_saved_with_the_payment(client, dao):
    dashboard_post(client, "/checkouts", {"proposal": PROPOSAL, "collegeId": "college-1"})
    assert dao.payments.find_one({"sessionId": "session-1"})["collegeId"] == "college-1"
