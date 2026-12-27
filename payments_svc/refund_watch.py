"""Spotting refunds that may be abused (YGPT-93). The rules are in docs/architecture/payments.md.

Every refund and chargeback costs the platform Stripe's fees. Frequent ones can also mean a
student and tutor book on the platform and then pay each other outside it.
"""
from datetime import timedelta

WINDOW = timedelta(days=30)
PERSON_LIMIT = 3  # refunds and chargebacks for one person, as student or tutor
PAIR_LIMIT = 2  # between the same student and tutor
RECENT = 10  # how many of a person's refunds an admin sees
# Not the student's or tutor's doing: the session could not be booked after they paid.
NOT_COUNTED = ("not_booked", "reschedule_not_applied")


def refund_events(payment):
    """The refunds and chargeback on one payment: [{sessionId, studentId, tutorId, at, amount, reason}]."""
    base = {"sessionId": payment.get("tipFor") or payment["sessionId"], "studentId": payment["studentId"],
            "tutorId": payment["tutorId"], "collegeId": payment.get("collegeId")}
    events = []
    if payment.get("refundedAt") and payment.get("refundReason") not in NOT_COUNTED:
        if payment["status"] == "refunded":
            # Less than the price if the student paid a cancellation fee.
            events.append({**base, "at": payment["refundedAt"], "amount": payment.get("refundedAmount", payment["amount"]),
                           "reason": payment.get("refundReason") or "refund"})
        elif payment.get("refundedAmount"):
            events.append({**base, "at": payment["refundedAt"], "amount": payment["refundedAmount"],
                           "reason": "partial_refund"})
    chargeback = payment.get("chargeback")
    if chargeback:
        events.append({**base, "at": chargeback["openedAt"], "amount": chargeback["amount"], "reason": "chargeback"})
    return events


def alerts_due(events):
    """The alerts these recent events call for: [{key, kind, people, count, sessionIds, collegeId}].

    A student and tutor together over PAIR_LIMIT get one alert. A person over PERSON_LIMIT gets
    their own, unless every one of their refunds is with a partner already in a pair alert.
    """
    events = sorted(events, key=lambda event: event["at"])
    pairs, people = {}, {}
    for event in events:
        pairs.setdefault((event["studentId"], event["tutorId"]), []).append(event)
        for person in (event["studentId"], event["tutorId"]):
            people.setdefault(person, []).append(event)
    alerts, in_pair_alerts = [], set()
    for (student_id, tutor_id), found in pairs.items():
        if len(found) >= PAIR_LIMIT:
            in_pair_alerts.add((student_id, tutor_id))
            alerts.append(_alert(f"pair-{student_id}-{tutor_id}", "pair", [student_id, tutor_id], found))
    for person, found in people.items():
        if len(found) >= PERSON_LIMIT and not all(
                (event["studentId"], event["tutorId"]) in in_pair_alerts for event in found):
            alerts.append(_alert(f"person-{person}", "person", [person], found))
    return alerts


def _alert(key, kind, people, events):
    return {"key": key, "kind": kind, "people": people, "count": len(events),
            "sessionIds": [event["sessionId"] for event in events], "collegeId": events[-1]["collegeId"]}


def history(payments, user_id, since):
    """What an admin sees about a person's payments, as student and as tutor."""
    summary = {"userId": user_id}
    recent = []
    for role, other in (("student", "tutor"), ("tutor", "student")):
        mine = [payment for payment in payments if payment[f"{role}Id"] == user_id]
        events = [event for payment in mine for event in refund_events(payment)]
        sessions = [payment for payment in mine
                    if payment.get("kind") not in ("tip", "reprice") and payment.get("providerPaymentId")]
        summary[f"as{role.title()}"] = {
            "paidSessions": len(sessions),
            "refunds": sum(event["reason"] != "chargeback" for event in events),
            "refundedTotal": sum(event["amount"] for event in events if event["reason"] != "chargeback"),
            "complaints": sum(payment.get("disputeKind") == "complaint" for payment in sessions),
            "refundDisputes": sum(payment.get("disputeKind") == "refund_dispute" for payment in sessions),
            "chargebacks": sum(event["reason"] == "chargeback" for event in events),
            # Cancelled less than 24 hours before the start by this person, as student or tutor.
            "lateCancellations": sum((payment.get("cancellation") or {}) == {"by": role, "late": True} for payment in sessions),
            "last30Days": sum(event["at"] >= since for event in events),
        }
        recent += [{**event, "role": role, "otherUserId": event[f"{other}Id"]} for event in events]
    recent.sort(key=lambda event: event["at"], reverse=True)
    summary["recent"] = [{field: event[field] for field in ("sessionId", "role", "otherUserId", "at", "amount", "reason")}
                         for event in recent[:RECENT]]
    # A student whose bank took a payment back.
    summary["flagged"] = summary["asStudent"]["chargebacks"] > 0
    return summary
