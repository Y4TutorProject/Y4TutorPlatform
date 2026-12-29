import os
from datetime import datetime, timedelta

from uuid import uuid4

from payments_svc.refund_policy import REVIEW_TIME
from payments_svc.refund_watch import WINDOW

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

# Payments the tutor may still be paid for, which need their card fee for the payout.
OWED_STATUSES = ["held", "payout_due", "refund_review", "complaint_review", "disputed", "partial_refund_pending",
                 "chargeback"]
# A chargeback holds a payment in any of these. One already being refunded is left to finish.
CHARGEBACK_HOLDS = ["confirming", "held", "payout_due", "paid_out", "refund_review", "complaint_review", "disputed"]
CHECKOUT_TIME = timedelta(minutes=60)
# Stripe needs a new checkout to stay open for at least 30 minutes.
MIN_CHECKOUT_TIME = timedelta(minutes=31)
# A tip is a payment of its own, kept with the session's payments under this ID.
TIP_PREFIX = "tip-"
# Paying a higher price for a reschedule is a payment of its own until the session moves. Then it
# replaces the session's payment, and the first one is refunded.
REPRICE_PREFIX = "reprice-"
# A notification not sent by then is dropped, as it would be out of date. Sent ones are
# deleted after NOTIFICATION_KEEP, which is long enough that none is sent twice.
NOTIFICATION_EXPIRY = timedelta(hours=24)
NOTIFICATION_KEEP = timedelta(days=30)


def reprice_id(session_id, at):
    return f"{REPRICE_PREFIX}{session_id}-{at}"


def tip_id(session_id):
    return TIP_PREFIX + session_id


def timestamp(when):
    """UTC times in one format, so the strings compare in time order."""
    return when.replace(microsecond=0).isoformat()


class MongoPaymentsDAO:
    """MongoDB access for payments, payouts and handled provider events.

    Every change of `status` checks the old status in the same write, so two
    requests at once cannot both act on a payment. The steps are in
    docs/architecture/payments.md.
    """

    def __init__(self, uri=None, db_name=None):
        self.client = MongoClient(uri or os.environ["MONGO_URI"],
                                  serverSelectionTimeoutMS=5000)
        self.db = self.client[db_name or os.getenv("MONGO_DB_NAME", "payments_db")]
        self.payments = self.db["payments"]
        self.provider_events = self.db["provider_events"]
        self.payout_accounts = self.db["payout_accounts"]
        self.payouts = self.db["payouts"]
        self.tutor_debts = self.db["tutor_debts"]
        self.refund_alerts = self.db["refund_alerts"]
        self.notifications = self.db["notifications"]

    def connect_to_database(self):
        self.client.admin.command('ping')

    def setup_database(self):
        self.payments.create_index([("sessionId", ASCENDING)], unique=True)
        self.payments.create_index([("status", ASCENDING)])
        self.payments.create_index([("tutorId", ASCENDING), ("status", ASCENDING)])
        self.payout_accounts.create_index([("tutorId", ASCENDING)], unique=True)
        self.payouts.create_index([("id", ASCENDING)], unique=True)
        self.payouts.create_index([("tutorId", ASCENDING), ("createdAt", DESCENDING)])
        self.payouts.create_index([("status", ASCENDING)])
        self.payments.create_index([("duplicatePayments", ASCENDING)], sparse=True)
        self.provider_events.create_index([("provider", ASCENDING), ("id", ASCENDING)], unique=True)
        self.payments.create_index([("providerPaymentId", ASCENDING)], sparse=True)
        self.payments.create_index([("chargeback.id", ASCENDING)], sparse=True)
        self.payments.create_index([("studentId", ASCENDING)])
        self.tutor_debts.create_index([("id", ASCENDING)], unique=True)
        self.tutor_debts.create_index([("tutorId", ASCENDING), ("createdAt", ASCENDING)])
        self.refund_alerts.create_index([("id", ASCENDING)], unique=True)
        self.refund_alerts.create_index([("key", ASCENDING), ("raisedAt", DESCENDING)])
        self.refund_alerts.create_index([("sent", ASCENDING)])
        self.notifications.create_index([("key", ASCENDING)], unique=True)
        self.notifications.create_index([("status", ASCENDING), ("createdAt", ASCENDING)])
        self.notifications.create_index([("deleteAt", ASCENDING)], expireAfterSeconds=0)

    def get_payments(self, session_ids):
        return list(self.payments.find({"sessionId": {"$in": session_ids}}, {"_id": 0}))

    def get_tips(self, session_ids):
        return list(self.payments.find({"sessionId": {"$in": [tip_id(sid) for sid in session_ids]}}, {"_id": 0}))

    def list_by_status(self, status):
        return list(self.payments.find({"status": status}, {"_id": 0}))

    def start_checkout(self, proposal, platform_percent, now, tip_for=None, college_id=None, reprice_for=None,
                       reprice_at=None, start_time=None):
        """Return the payment for a proposal, ready for a checkout unless it was already paid.

        An expired checkout is replaced by raising checkoutAttempt, and so is one for a different
        amount, as when a student changes their tip. Only one is open at a time.
        """
        expires_at = timestamp(now + CHECKOUT_TIME)
        tip = {"kind": "tip", "tipFor": tip_for} if tip_for else {}
        if reprice_for:
            tip = {"kind": "reprice", "repriceFor": reprice_for, "repriceAt": reprice_at}
        try:
            self.payments.update_one({"sessionId": proposal["id"]}, {"$setOnInsert": {
                **tip,
                # The student's college, so automatic tickets about refunds go to its admins.
                "collegeId": college_id,
                # When the session starts, for the words of notifications about it.
                "startTime": start_time or (proposal.get("startTime") if isinstance(proposal.get("startTime"), str)
                                            else None),
                "tutorId": proposal["tutorId"],
                "studentId": proposal["studentId"],
                "amount": proposal["price"],
                "platformPercent": platform_percent,
                "status": "awaiting_payment",
                "checkoutAttempt": 1,
                "checkoutExpiresAt": expires_at,
                "createdAt": timestamp(now),
            }}, upsert=True)
        except DuplicateKeyError:
            pass  # another request created it first
        payment = self.payments.find_one({"sessionId": proposal["id"]}, {"_id": 0})
        if payment["status"] != "awaiting_payment":
            return payment
        time_left = datetime.fromisoformat(payment["checkoutExpiresAt"]) - now
        same_amount = payment["amount"] == proposal["price"]
        if same_amount and time_left > (timedelta(0) if payment.get("checkoutUrl") else MIN_CHECKOUT_TIME):
            return payment
        self.payments.update_one(
            {"sessionId": proposal["id"], "status": "awaiting_payment", "checkoutAttempt": payment["checkoutAttempt"]},
            {"$set": {"checkoutExpiresAt": expires_at, "amount": proposal["price"]},
             "$inc": {"checkoutAttempt": 1}, "$unset": {"checkoutUrl": ""}},
        )
        return self.payments.find_one({"sessionId": proposal["id"]}, {"_id": 0})

    def save_checkout(self, payment, url):
        self.payments.update_one(
            {"sessionId": payment["sessionId"], "checkoutAttempt": payment["checkoutAttempt"]},
            {"$set": {"checkoutUrl": url}},
        )

    def mark_paid(self, session_id, provider_payment_id, now):
        """Record a payment. A second one for the same session is listed to be refunded.

        A tip has nothing to book and no dispute period, so it is due to the tutor straight away.
        """
        paid = {"providerPaymentId": provider_payment_id, "paidAt": timestamp(now)}
        if session_id.startswith(TIP_PREFIX):
            moved = self._move(session_id, ["awaiting_payment"], "payout_due", disputeEndsAt=timestamp(now), **paid)
        elif session_id.startswith(REPRICE_PREFIX):
            moved = self._move(session_id, ["awaiting_payment"], "reprice_paid", **paid)
        else:
            moved = self._move(session_id, ["awaiting_payment"], "confirming", **paid)
        if moved:
            return True
        return self.payments.update_one(
            {"sessionId": session_id, "providerPaymentId": {"$nin": [provider_payment_id, None]}},
            {"$addToSet": {"duplicatePayments": provider_payment_id}},
        ).matched_count == 1

    def record_session_status(self, session_id, status):
        """Save the session's status. A late event cannot undo a completed or cancelled one."""
        earlier = {"booked": [None], "completed": [None, "booked"], "cancelled": [None, "booked", "completed"]}
        self.payments.update_one(
            {"sessionId": session_id, "sessionStatus": {"$in": earlier[status]}},
            {"$set": {"sessionStatus": status}},
        )

    def save_start_time(self, session_id, start_time):
        """The session's start time from sessions_svc, which changes when it is rescheduled."""
        self.payments.update_many({"$or": [{"sessionId": session_id}, {"tipFor": session_id}]},
                                  {"$set": {"startTime": start_time}})

    def session_confirmed(self, session_id):
        return self._move(session_id, ["confirming"], "held")

    def start_refund(self, session_id, allowed, reason):
        return self._move(session_id, allowed, "refund_pending", refundReason=reason)

    def save_cancellation(self, session_id, by, late):
        """Who cancelled and whether it was less than 24 hours before, for admins' history."""
        self.payments.update_one({"sessionId": session_id}, {"$set": {"cancellation": {"by": by, "late": late}}})

    def start_refund_review(self, session_id, ends_at, fee):
        """A student cancelled late. Until `ends_at` the tutor can dispute it or let it go (decision 036)."""
        return self._move(session_id, ["confirming", "held"], "refund_review", refundReason="student_cancelled",
                          refundReviewEndsAt=timestamp(ends_at), cancellationFee=fee)

    def let_it_go(self, session_id, tutor_id):
        """The tutor accepts the student's reason, so the platform keeps only the fixed fee. Returns whether it did."""
        found = self.payments.find_one({"sessionId": session_id, "tutorId": tutor_id, "status": "refund_review"})
        if not found:
            return False
        fixed = found["cancellationFee"]["fixedFee"]
        return self._move(session_id, ["refund_review"], "fee_refund_pending", cancellationFee={
            **found["cancellationFee"], "platformFee": 0, "total": fixed, "waivedByTutor": True})

    def end_refund_reviews(self, now):
        """The tutor did not dispute in time, so the student is refunded less the late cancellation fee."""
        self.payments.update_many(
            {"status": "refund_review", "refundReviewEndsAt": {"$lte": timestamp(now)}},
            {"$set": {"status": "fee_refund_pending"}},
        )

    def start_fee_refund(self, session_id, fee):
        """The student cancelled, so the platform keeps a cancellation fee. The worker refunds the rest."""
        return self._move(session_id, ["confirming", "held"], "fee_refund_pending",
                          refundReason="student_cancelled", cancellationFee=fee)

    def fee_refund_made(self, session_id, refunded, now):
        self._move(session_id, ["fee_refund_pending"], "refunded", refundedAmount=refunded, refundedAt=timestamp(now))

    # Disputes. Each one has a help ticket in the moderation service, where an admin decides it.

    def open_dispute(self, session_id, user_id, ticket_id, now):
        """Hold the payment for an admin. Returns it, or None if this person cannot dispute it.

        A student can complain about a completed session during its dispute period. The tutor
        then has 24 hours to accept it, which refunds the student, or reject it, which passes it
        to an admin. A tutor can dispute a student's late cancellation after the 14-day cooling-off
        period, which goes straight to an admin. Asking again returns the dispute already open.
        """
        found = self.payments.find_one({"sessionId": session_id}, {"_id": 0})
        if found is None:
            return None
        if found["status"] in ("disputed", "complaint_review"):
            return found if found.get("disputeOpenedBy") == user_id else None
        complaint = ({"studentId": user_id, "status": "held", "sessionStatus": "completed",
                      "disputeEndsAt": {"$gt": timestamp(now)}},
                     {"status": "complaint_review", "complaintReviewEndsAt": timestamp(now + REVIEW_TIME)})
        refund = ({"tutorId": user_id, "status": "refund_review"}, {"status": "disputed"})
        for kind, (rule, changes) in (("complaint", complaint), ("refund_dispute", refund)):
            if self.payments.update_one({"sessionId": session_id, **rule}, {"$set": {
                    **changes, "disputeKind": kind, "disputeTicketId": ticket_id,
                    "disputeOpenedBy": user_id, "disputedAt": timestamp(now)}}).modified_count == 1:
                return self.payments.find_one({"sessionId": session_id}, {"_id": 0})
        return None

    def answer_complaint(self, session_id, ticket_id, accept):
        """The tutor accepts, refunding the student in full, or rejects, passing it to an admin.

        Returns whether that answer was made, including by an earlier request.
        """
        changes = {"status": "refund_pending", "refundReason": "complaint_accepted"} if accept else {"status": "disputed"}
        if self.payments.update_one({"sessionId": session_id, "disputeTicketId": ticket_id, "status": "complaint_review"},
                                    {"$set": changes}).modified_count == 1:
            return True
        found = self.payments.find_one({"sessionId": session_id, "disputeTicketId": ticket_id}) or {}
        if accept:
            return found.get("refundReason") == "complaint_accepted"
        return found.get("status") == "disputed" or found.get("disputeDecision") is not None

    def list_unanswered_complaints(self, now):
        return list(self.payments.find(
            {"status": "complaint_review", "complaintReviewEndsAt": {"$lte": timestamp(now)}}, {"_id": 0}))

    def complaint_unanswered(self, session_id):
        """The tutor did not answer in time, so the student is refunded."""
        self._move(session_id, ["complaint_review"], "refund_pending", refundReason="complaint_unanswered")

    def resolve_dispute(self, session_id, ticket_id, outcome, refund_amount, now):
        """Carry out an admin's decision. Returns whether it was made, including by an earlier request."""
        decision = {"outcome": outcome, "refundAmount": refund_amount}
        found = self.payments.find_one({"sessionId": session_id, "disputeTicketId": ticket_id}) or {}
        # For a late cancellation, refunding means the usual refund, less the cancellation fee.
        refund = ({"status": "fee_refund_pending"} if found.get("disputeKind") == "refund_dispute"
                  else {"status": "refund_pending", "refundReason": "dispute"})
        changes = {
            "refund": refund,
            "partial_refund": {"status": "partial_refund_pending", "refundAmount": refund_amount},
            # The admin has looked into it, so the tutor does not wait for the rest of the dispute period.
            "pay_tutor": {"status": "payout_due", "disputeEndsAt": timestamp(now)},
        }[outcome]
        if self.payments.update_one(
                {"sessionId": session_id, "status": "disputed", "disputeTicketId": ticket_id},
                {"$set": {**changes, "disputeDecision": {**decision, "at": timestamp(now)}}}).modified_count == 1:
            return True
        found = self.payments.find_one({"sessionId": session_id, "disputeTicketId": ticket_id}) or {}
        made = found.get("disputeDecision") or {}
        return (made.get("outcome"), made.get("refundAmount")) == (outcome, refund_amount)

    def partial_refund_made(self, session_id, now):
        """The tutor is then owed the rest, straight away."""
        found = self.payments.find_one({"sessionId": session_id, "status": "partial_refund_pending"})
        if found:
            self._move(session_id, ["partial_refund_pending"], "payout_due", refundedAmount=found["refundAmount"],
                       refundedAt=timestamp(now), disputeEndsAt=timestamp(now))

    def start_dispute_period(self, session_id, ends_at):
        """Save when the tutor can be paid. A repeated event does not change it."""
        self.payments.update_one(
            {"sessionId": session_id, "sessionStatus": "completed", "disputeEndsAt": None},
            {"$set": {"disputeEndsAt": timestamp(ends_at)}},
        )

    def end_dispute_periods(self, now):
        """Mark payments as due to the tutor once the dispute period is over."""
        self.payments.update_many(
            {"status": "held", "disputeEndsAt": {"$lte": timestamp(now)}}, {"$set": {"status": "payout_due"}},
        )

    def skip_dispute_period(self, session_id, user_id, now):
        """For testing. Returns whether this person had a dispute period to skip."""
        return self.payments.update_one(
            {"sessionId": session_id, "status": "held", "disputeEndsAt": {"$type": "string"},
             "$or": [{"tutorId": user_id}, {"studentId": user_id}]},
            {"$set": {"status": "payout_due", "disputeEndsAt": timestamp(now)}},
        ).modified_count == 1

    # Chargebacks: the student's bank takes a payment back. The platform pays Stripe's dispute fee.

    def chargeback_opened(self, provider_payment_id, chargeback_id, amount, reason, now):
        """Hold the payment until the bank decides. Returns it, or None if no payment matches."""
        found = self.payments.find_one({"providerPaymentId": provider_payment_id}, {"_id": 0})
        if found is None or (found.get("chargeback") or {}).get("id") == chargeback_id:
            return found
        # Paid out already, or about to be, so losing means the tutor owes it back.
        paid_out = found["status"] == "paid_out" or self._in_payout(found["sessionId"])
        changes = {"chargeback": {"id": chargeback_id, "amount": amount, "reason": reason, "status": "open",
                                  "openedAt": timestamp(now), "statusBefore": found["status"], "paidOut": paid_out}}
        if found["status"] in CHARGEBACK_HOLDS:
            changes["status"] = "chargeback"
        self.payments.update_one({"sessionId": found["sessionId"], "chargeback.id": {"$ne": chargeback_id}},
                                 {"$set": changes})
        return self.payments.find_one({"sessionId": found["sessionId"]}, {"_id": 0})

    def chargeback_closed(self, chargeback_id, won, now):
        """Release the payment if the platform won. If not, and the tutor was paid, they owe it back."""
        found = self.payments.find_one({"chargeback.id": chargeback_id, "chargeback.status": "open"}, {"_id": 0})
        if found is None:
            return None
        chargeback = found["chargeback"]
        held = found["status"] == "chargeback"
        if won:
            status = ("paid_out" if chargeback["paidOut"] else chargeback["statusBefore"]) if held else found["status"]
        else:
            status = "charged_back" if held else found["status"]
        self.payments.update_one({"sessionId": found["sessionId"], "chargeback.status": "open"}, {"$set": {
            "status": status, "chargeback.status": "won" if won else "lost", "chargeback.closedAt": timestamp(now)}})
        if not won and chargeback["paidOut"]:
            owed = self._tutor_share(found)
            if owed > 0:
                self.tutor_debts.update_one({"id": chargeback_id}, {"$setOnInsert": {
                    "tutorId": found["tutorId"], "sessionId": found["sessionId"], "amount": owed,
                    "outstanding": owed, "createdAt": timestamp(now), "payoutIds": []}}, upsert=True)
        return self.payments.find_one({"sessionId": found["sessionId"]}, {"_id": 0})

    @staticmethod
    def _tutor_share(payment):
        """About what the tutor was paid for this payment: what was kept, less its card fee and the platform's share."""
        kept = payment["amount"] - payment.get("refundedAmount", 0) - payment.get("cardFee", 0)
        return max(kept * (100 - payment["platformPercent"]) // 100, 0)

    def _in_payout(self, session_id):
        return self.payouts.find_one({"sessionIds": session_id, "status": {"$in": ["pending", "sent"]}}) is not None

    def outstanding_debt(self, tutor_id):
        return sum(debt["outstanding"] for debt in self.tutor_debts.find({"tutorId": tutor_id, "outstanding": {"$gt": 0}}))

    def _recover_debts(self, tutor_id, amount, payout_id):
        """Mark `amount` of the tutor's debts, oldest first, as taken from this payout."""
        for debt in self.tutor_debts.find({"tutorId": tutor_id, "outstanding": {"$gt": 0}}).sort("createdAt", ASCENDING):
            if amount <= 0:
                break
            taken = min(amount, debt["outstanding"])
            self.tutor_debts.update_one({"id": debt["id"]}, {"$inc": {"outstanding": -taken},
                                                             "$push": {"payoutIds": payout_id}})
            amount -= taken

    # Refunds to watch, and the automatic tickets about them.

    def list_recent_refunds(self, since):
        return list(self.payments.find({"$or": [{"refundedAt": {"$gte": timestamp(since)}},
                                                {"chargeback.openedAt": {"$gte": timestamp(since)}}]}, {"_id": 0}))

    def list_payments_of(self, user_id):
        return list(self.payments.find({"$or": [{"studentId": user_id}, {"tutorId": user_id}]}, {"_id": 0}))

    def save_alert(self, alert, now):
        """Keep an alert for moderation, unless the same one was raised in the last 30 days. Returns whether it is new."""
        if self.refund_alerts.find_one({"key": alert["key"], "raisedAt": {"$gte": timestamp(now - WINDOW)}}):
            return False
        self.refund_alerts.insert_one({**alert, "id": str(uuid4()), "raisedAt": timestamp(now), "sent": False})
        return True

    def list_unsent_alerts(self):
        return list(self.refund_alerts.find({"sent": False}, {"_id": 0}))

    def alert_sent(self, alert_id):
        self.refund_alerts.update_one({"id": alert_id}, {"$set": {"sent": True}})

    # Notifications for notification_svc, sent by worker.py. The key stops one being saved twice.

    def queue_notification(self, key, kind, recipient_id, role, payload, now):
        self.notifications.update_one({"key": key}, {"$setOnInsert": {
            "kind": kind, "recipientId": recipient_id, "role": role, "payload": payload, "status": "pending", "attempts": 0,
            "createdAt": timestamp(now), "deleteAt": now + NOTIFICATION_KEEP}}, upsert=True)

    def list_pending_notifications(self, now, limit=20):
        """The oldest pending notifications. Ones too old to send are dropped first."""
        self.notifications.update_many(
            {"status": "pending", "createdAt": {"$lt": timestamp(now - NOTIFICATION_EXPIRY)}},
            {"$set": {"status": "expired"}})
        return list(self.notifications.find({"status": "pending"}, {"_id": 0}).sort("createdAt", ASCENDING).limit(limit))

    def notification_failed(self, key):
        """A try that may or may not have been saved, so the next one is sent as a retry."""
        self.notifications.update_one({"key": key}, {"$inc": {"attempts": 1}})

    def notification_done(self, key, status):
        """Sent, refused by notification_svc, or not_sent when it isn't set up."""
        self.notifications.update_one({"key": key, "status": "pending"}, {"$set": {"status": status}})

    # Payouts. An account's openPayoutId is a lock, so only one payout for a tutor is made at a time.

    def list_missing_card_fees(self):
        return list(self.payments.find(
            {"status": {"$in": OWED_STATUSES}, "cardFee": {"$exists": False}}, {"_id": 0}))

    def save_card_fee(self, session_id, card_fee, funds_available_at):
        self.payments.update_one({"sessionId": session_id}, {"$set": {
            "cardFee": card_fee, "fundsAvailableAt": timestamp(funds_available_at)}})

    def list_payout_due(self, tutor_id):
        return list(self.payments.find({"tutorId": tutor_id, "status": "payout_due"}, {"_id": 0}))

    def list_ready_for_payout(self, tutor_id, due_by):
        """Payments past their dispute period, with the money released by the provider, by this time."""
        return list(self.payments.find({"tutorId": tutor_id, **self._ready(due_by)}, {"_id": 0}))

    def list_tutors_to_pay(self, due_by):
        return self.payments.distinct("tutorId", self._ready(due_by))

    @staticmethod
    def _ready(due_by):
        return {"status": "payout_due", "disputeEndsAt": {"$lte": timestamp(due_by)},
                "fundsAvailableAt": {"$lte": timestamp(due_by)}}

    def get_account(self, tutor_id):
        return self.payout_accounts.find_one({"tutorId": tutor_id}, {"_id": 0})

    def save_account(self, tutor_id, account_id):
        try:
            self.payout_accounts.update_one({"tutorId": tutor_id}, {"$setOnInsert": {
                "accountId": account_id, "ready": False, "checkedAt": None, "openPayoutId": None}}, upsert=True)
        except DuplicateKeyError:
            pass  # another request saved it first
        return self.get_account(tutor_id)

    def save_account_check(self, tutor_id, ready, now):
        self.payout_accounts.update_one(
            {"tutorId": tutor_id}, {"$set": {"ready": ready, "checkedAt": timestamp(now)}})

    @staticmethod
    def account_checked_since(account, when):
        return account["checkedAt"] is not None and account["checkedAt"] > timestamp(when)

    def lock_payouts(self, tutor_id, payout_id, now):
        """Returns whether this payout may go ahead."""
        return self.payout_accounts.update_one(
            {"tutorId": tutor_id, "ready": True, "openPayoutId": None},
            {"$set": {"openPayoutId": payout_id, "openPayoutAt": timestamp(now)}},
        ).modified_count == 1

    def unlock_payouts(self, tutor_id, payout_id):
        self.payout_accounts.update_one(
            {"tutorId": tutor_id, "openPayoutId": payout_id}, {"$set": {"openPayoutId": None}})

    def remove_stale_locks(self, before):
        """Free tutors whose payout stopped before it was saved, such as in a restart."""
        for account in self.payout_accounts.find(
                {"openPayoutId": {"$ne": None}, "openPayoutAt": {"$lte": timestamp(before)}}):
            if self.payouts.find_one({"id": account["openPayoutId"]}) is None:
                self.unlock_payouts(account["tutorId"], account["openPayoutId"])

    def account_fee_taken(self, tutor_id, month):
        return self.payouts.find_one({"tutorId": tutor_id, "month": month, "accountFee": {"$gt": 0}}) is not None

    def save_payout(self, payout, now):
        """Called with the tutor's payouts locked, so a debt cannot be taken twice."""
        self.payouts.insert_one({**payout, "createdAt": timestamp(now)})
        if payout.get("owedBack"):
            self._recover_debts(payout["tutorId"], payout["owedBack"], payout["id"])
        return self.payouts.find_one({"id": payout["id"]}, {"_id": 0})

    def list_payouts(self, tutor_id):
        return list(self.payouts.find({"tutorId": tutor_id}, {"_id": 0}).sort("createdAt", DESCENDING).limit(12))

    def list_pending_payouts(self):
        return list(self.payouts.find({"status": "pending"}, {"_id": 0}))

    def payout_refused(self, payout_id):
        self.payouts.update_one({"id": payout_id}, {"$inc": {"attempt": 1}})

    def payout_sent(self, payout, transfer_id, now):
        """The payout changes last, so this is repeated if it stops part way."""
        self.payments.update_many({"sessionId": {"$in": payout["sessionIds"]}, "status": "payout_due"},
                                  {"$set": {"status": "paid_out", "payoutId": payout["id"]}})
        self.unlock_payouts(payout["tutorId"], payout["id"])
        self.payouts.update_one({"id": payout["id"]}, {"$set": {
            "status": "sent", "providerTransferId": transfer_id, "sentAt": timestamp(now)}})

    def refund_made(self, session_id, now):
        return self._move(session_id, ["refund_pending"], "refunded", refundedAt=timestamp(now))

    # A reschedule at a different price.

    def get_reprices(self, session_ids):
        """The latest higher-price payment for each session, by session ID."""
        latest = {}
        for payment in self.payments.find({"repriceFor": {"$in": list(session_ids)}}, {"_id": 0}).sort("createdAt", 1):
            latest[payment["repriceFor"]] = payment
        return latest

    def merge_reprice(self, reprice):
        """The session moved, so the higher payment replaces the first one, which is refunded in full.

        The 14-day cooling-off period still runs from the first payment. Safe to repeat.
        """
        main = self.payments.find_one({"sessionId": reprice["repriceFor"]}) or {}
        if main.get("providerPaymentId") != reprice["providerPaymentId"]:
            self.payments.update_one(
                {"sessionId": reprice["repriceFor"], "providerPaymentId": main.get("providerPaymentId")},
                {"$set": {"providerPaymentId": reprice["providerPaymentId"], "amount": reprice["amount"],
                          "repricedAt": reprice["paidAt"]},
                 "$unset": {"cardFee": "", "fundsAvailableAt": ""},  # worked out again for the new payment
                 "$addToSet": {"duplicatePayments": main.get("providerPaymentId")}})
        self._move(reprice["sessionId"], ["reprice_paid"], "merged")

    def reprice_down(self, session_id, price):
        """The student accepted a lower price, so the difference is refunded. A repeated event changes nothing."""
        found = self.payments.find_one({"sessionId": session_id, "status": "held"}) or {}
        if found and price < found["amount"]:
            self.payments.update_one({"sessionId": session_id, "amount": found["amount"]}, {
                "$set": {"amount": price}, "$inc": {"priceRefundPending": found["amount"] - price}})

    def list_price_refunds(self):
        return list(self.payments.find({"priceRefundPending": {"$gt": 0}}, {"_id": 0}))

    def price_refund_made(self, session_id, amount):
        self.payments.update_one({"sessionId": session_id, "priceRefundPending": amount},
                                 {"$set": {"priceRefundPending": 0}, "$inc": {"priceRefunded": amount}})

    def list_duplicates(self):
        """(session ID, provider payment ID) for each extra payment to refund."""
        return [(payment["sessionId"], provider_payment_id)
                for payment in self.payments.find({"duplicatePayments": {"$exists": True}})
                for provider_payment_id in payment["duplicatePayments"]]

    def duplicate_refunded(self, session_id, provider_payment_id):
        self.payments.update_one({"sessionId": session_id}, {
            "$pull": {"duplicatePayments": provider_payment_id},
            "$addToSet": {"refundedDuplicates": provider_payment_id},
        })

    def event_handled(self, provider, event_id):
        return self.provider_events.find_one({"provider": provider, "id": event_id}) is not None

    def mark_event_handled(self, provider, event_id, event_type):
        self.provider_events.update_one(
            {"provider": provider, "id": event_id},
            {"$set": {"type": event_type}},
            upsert=True,
        )

    def _move(self, session_id, allowed, new_status, **details):
        """Change the status if it is one of `allowed`. Returns whether it changed."""
        return self.payments.update_one(
            {"sessionId": session_id, "status": {"$in": allowed}},
            {"$set": {"status": new_status, **details}},
        ).modified_count == 1
