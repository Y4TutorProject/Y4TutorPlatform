import hashlib
import hmac
import os
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from payments_svc.providers.PaymentProvider import InvalidWebhook, ProviderError
from payments_svc.notifications_client import euro, session_when
from payments_svc.payments_dao.MongoPaymentsDAO import TIP_PREFIX, reprice_id, tip_id
from payments_svc.payouts import check_account, start_payout, summary
from payments_svc.refund_policy import (
    REVIEW_TIME, cancellation_fees, charges_cancellation_fee, cooling_off_end, dispute_period_end, in_cooling_off,
    is_late, most_a_tutor_can_win,
)
from payments_svc.refund_watch import WINDOW, history

SESSION_STATUSES = {
    "session.booked": "booked",
    "session.completed": "completed",
    "session.cancelled": "cancelled",
}
PROPOSAL_FIELDS = ["id", "tutorId", "studentId"]
DISPUTE_OUTCOMES = ("refund", "partial_refund", "pay_tutor")
# Tips in cents. Below €1 the card fee would take a large part of it.
MIN_TIP, MAX_TIP = 100, 10_000
# A student can tip after a completed session, unless it was refunded or is disputed.
TIPPABLE = ("held", "payout_due", "paid_out")
# What the dashboard may show about a payment.
PUBLIC_FIELDS = ["sessionId", "status", "amount", "refundReason", "cancellationFee", "refundReviewEndsAt",
                 "disputeEndsAt", "disputeKind", "disputeDecision", "refundedAmount",
                 "complaintReviewEndsAt", "chargebackStatus"]


def make_provider(config):
    """The payment provider chosen by PAYMENT_PROVIDER."""
    if config["PAYMENT_PROVIDER"] == "stripe":
        from payments_svc.providers.StripeProvider import StripeProvider
        return StripeProvider(config["STRIPE_SECRET_KEY"], config["STRIPE_WEBHOOK_SECRET"])
    raise RuntimeError(f"Unknown payment provider: {config['PAYMENT_PROVIDER']}")


def fee_percent(value):
    """The platform's share of each payment, as a whole percentage."""
    try:
        percent = int(value)
    except (TypeError, ValueError):
        percent = -1
    if not 0 <= percent <= 100:
        raise RuntimeError("PLATFORM_FEE_PERCENT must be a whole number from 0 to 100")
    return percent


def create_app(config=None, dao=None, provider=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DASHBOARD_SHARED_SECRET=os.environ.get("DASHBOARD_SHARED_SECRET"),
        EVENTS_SHARED_SECRET=os.environ.get("EVENTS_SHARED_SECRET"),
        MODERATION_SHARED_SECRET=os.environ.get("MODERATION_SHARED_SECRET"),
        MODERATION_API_URL=os.environ.get("MODERATION_API_URL"),
        # The dashboard, which passes worker.py's notifications on to notification_svc, and the
        # secret they are signed with. Without both, none are sent.
        DASHBOARD_API_URL=os.environ.get("DASHBOARD_API_URL"),
        NOTIFICATIONS_SHARED_SECRET=os.environ.get("NOTIFICATIONS_SHARED_SECRET"),
        SESSIONS_API_URL=os.environ.get("SESSIONS_API_URL"),
        # Turns on the routes behind the test buttons. Keep it off in deployment.
        DEV_MODE=os.environ.get("DEV_MODE", "false").lower() == "true",
        PUBLIC_BASE_URL=os.environ.get("PUBLIC_BASE_URL") or "http://localhost:8080",
        PLATFORM_FEE_PERCENT=os.environ.get("PLATFORM_FEE_PERCENT") or 15,
        PAYMENT_PROVIDER=os.environ.get("PAYMENT_PROVIDER") or "stripe",
        STRIPE_SECRET_KEY=os.environ.get("STRIPE_SECRET_KEY"),
        STRIPE_WEBHOOK_SECRET=os.environ.get("STRIPE_WEBHOOK_SECRET"),
    )
    if config:
        app.config.update(config)

    percent = fee_percent(app.config["PLATFORM_FEE_PERCENT"])
    if provider is None:
        provider = make_provider(app.config)

    if dao is None:
        from payments_svc.payments_dao.MongoPaymentsDAO import MongoPaymentsDAO
        dao = MongoPaymentsDAO()
        dao.connect_to_database()
        dao.setup_database()
    app.extensions.update(payments_dao=dao, payment_provider=provider)

    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({"status": "healthy"}), 200

    def _signed_by(caller, secret):
        """Whether the calling service signed this request body with the secret we share with it."""
        signature = request.headers.get(f"X-{caller}-Signature")
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode(),
                            request.get_data(cache=True),
                            hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature.encode(), expected.encode())

    @app.route("/events/sessions", methods=["POST"])
    def session_event():
        if not _signed_by("Sessions", app.config["EVENTS_SHARED_SECRET"]):
            return jsonify({"error": "Unauthorized"}), 401

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid JSON"}), 400
        event, session = data.get("event"), data.get("session")

        if not isinstance(event, str) or event not in (*SESSION_STATUSES, "session.repriced"):
            return jsonify({"error": "Unknown event"}), 400
        if not isinstance(session, dict) or not isinstance(session.get("id"), str):
            return jsonify({"error": "Session details are missing"}), 400
        if event == "session.repriced":  # a reschedule at a lower price
            if type(session.get("price")) is int:
                dao.reprice_down(session["id"], session["price"])
            return jsonify({"received": True}), 200

        dao.record_session_status(session["id"], SESSION_STATUSES[event])
        if isinstance(session.get("startTime"), str):
            dao.save_start_time(session["id"], session["startTime"])
        if event == "session.completed":
            dao.start_dispute_period(session["id"], dispute_period_end(session, datetime.now(timezone.utc)))
        if event == "session.cancelled":
            payment = next(iter(dao.get_payments([session["id"]])), None)
            free = payment is None or in_cooling_off(payment, session)
            late = is_late(session)
            if session.get("cancelledBy") in ("student", "tutor"):
                dao.save_cancellation(session["id"], session["cancelledBy"], late)
            if charges_cancellation_fee(session) and not free:
                fees = cancellation_fees(payment["amount"], payment["platformPercent"])
                fee = {"fixedFee": min(fees["fixedFee"], payment["amount"]), "late": late,
                       "platformFee": fees["late"] - fees["early"] if late else 0,
                       "total": fees["late" if late else "early"]}
                if late:  # the tutor can dispute it or let it go (decision 036)
                    dao.start_refund_review(session["id"], datetime.now(timezone.utc) + REVIEW_TIME, fee)
                else:
                    dao.start_fee_refund(session["id"], fee)
            else:
                reason = ("cancelled_after_review" if session.get("cancelledAfterReview")
                          else "cooling_off" if session.get("cancelledBy") == "student" else "cancelled")
                dao.start_refund(session["id"], ["confirming", "held"], reason)
        return jsonify({"received": True}), 200

    def _dashboard_json():
        """The body of a dashboard request, or None if it is not signed or not a JSON object."""
        if not _signed_by("Dashboard", app.config["DASHBOARD_SHARED_SECRET"]):
            return None
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else None

    @app.route("/checkouts", methods=["POST"])
    def create_checkout():
        """Start or continue paying for a proposal. The dashboard has checked who is asking."""
        data = _dashboard_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        proposal = data.get("proposal")
        if (not isinstance(proposal, dict) or type(proposal.get("price")) is not int or proposal["price"] <= 0
                or not all(isinstance(proposal.get(field), str) for field in PROPOSAL_FIELDS)):
            return jsonify({"error": "Proposal details are missing"}), 400

        college_id = data.get("collegeId") if isinstance(data.get("collegeId"), str) else None
        payment = dao.start_checkout(proposal, percent, datetime.now(timezone.utc), college_id=college_id)
        if payment["status"] != "awaiting_payment":
            return jsonify({"error": "This session has already been paid for."}), 409
        return _checkout_url(payment, f"paid={payment['sessionId']}")

    def _checkout_url(payment, returned):
        """The checkout page for an unpaid payment, made the first time it is asked for."""
        if not payment.get("checkoutUrl"):
            page = app.config["PUBLIC_BASE_URL"].rstrip("/") + "/dashboard"
            try:
                payment["checkoutUrl"] = provider.create_checkout(payment, f"{page}?{returned}", page)
            except ProviderError as error:
                app.logger.warning("Checkout failed (%s)", error)
                return jsonify({"error": "Payments are unavailable right now. Try again soon."}), 502
            dao.save_checkout(payment, payment["checkoutUrl"])
        return jsonify({"url": payment["checkoutUrl"]}), 200

    @app.route("/tips", methods=["POST"])
    def tip_tutor():
        """Start paying a tip for a completed session. The dashboard has checked the student and session."""
        data = _dashboard_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        session_id, student_id, amount = data.get("sessionId"), data.get("studentId"), data.get("amount")
        if not isinstance(session_id, str) or not isinstance(student_id, str):
            return jsonify({"error": "sessionId and studentId are required"}), 400
        if type(amount) is not int or not MIN_TIP <= amount <= MAX_TIP:
            return jsonify({"error": f"A tip must be from €{MIN_TIP // 100} to €{MAX_TIP // 100}."}), 400
        session_payment = next(iter(dao.get_payments([session_id])), None)
        if (session_payment is None or session_payment["studentId"] != student_id
                or session_payment.get("sessionStatus") != "completed" or session_payment["status"] not in TIPPABLE):
            return jsonify({"error": "You can only tip after a completed session that was not refunded or disputed."}), 409
        tip = dao.start_checkout({"id": tip_id(session_id), "tutorId": session_payment["tutorId"], "studentId": student_id,
                                  "price": amount}, 0, datetime.now(timezone.utc), tip_for=session_id,
                                 college_id=session_payment.get("collegeId"),
                                 start_time=session_payment.get("startTime"))
        if tip["status"] != "awaiting_payment":
            return jsonify({"error": "You have already tipped for this session."}), 409
        return _checkout_url(tip, f"tipped={session_id}")

    @app.route("/reschedule-checkouts", methods=["POST"])
    def pay_for_reschedule():
        """The student pays the higher price the tutor set for a new time. The dashboard has checked both.

        The student pays the new price in full. Once the session moves, the first payment is refunded.
        """
        data = _dashboard_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        session_id, student_id, at, price = data.get("sessionId"), data.get("studentId"), data.get("at"), data.get("price")
        if not all(isinstance(value, str) and value for value in (session_id, student_id, at)) or type(price) is not int:
            return jsonify({"error": "sessionId, studentId, at and price are required"}), 400
        main = next(iter(dao.get_payments([session_id])), None)
        if main is None or main["studentId"] != student_id or main["status"] != "held" or price <= main["amount"]:
            return jsonify({"error": "This session cannot be moved to a higher price now."}), 409
        reprice = dao.start_checkout({"id": reprice_id(session_id, at), "tutorId": main["tutorId"], "studentId": student_id,
                                      "price": price}, main["platformPercent"], datetime.now(timezone.utc),
                                     college_id=main.get("collegeId"), reprice_for=session_id, reprice_at=at,
                                     start_time=main.get("startTime"))
        if reprice["status"] != "awaiting_payment":
            return jsonify({"error": "You have already paid for this new time."}), 409
        return _checkout_url(reprice, f"rescheduled={session_id}")

    @app.route("/refund-reviews", methods=["POST"])
    def let_late_cancellation_go():
        """The tutor accepts a late cancellation, so the platform keeps only the fixed fee.

        Disputing it opens a help ticket instead.
        """
        data = _dashboard_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        session_id, tutor_id = data.get("sessionId"), data.get("tutorId")
        if not isinstance(session_id, str) or not isinstance(tutor_id, str) or data.get("accept") is not True:
            return jsonify({"error": "sessionId, tutorId and accept: true are required"}), 400
        if not dao.let_it_go(session_id, tutor_id):
            return jsonify({"error": "There is no cancellation waiting for your answer."}), 409
        return jsonify({"status": "fee_refund_pending"}), 200

    @app.route("/payments/lookup", methods=["POST"])
    def lookup_payments():
        """The payments for a list of sessions, by session ID."""
        data = _dashboard_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        session_ids = data.get("sessionIds")
        if not isinstance(session_ids, list) or not all(isinstance(item, str) for item in session_ids):
            return jsonify({"error": "sessionIds is required"}), 400
        tips = {tip["tipFor"]: {"amount": tip["amount"], "status": tip["status"]} for tip in dao.get_tips(session_ids)}
        reprices = dao.get_reprices(session_ids)
        # What cancelling would cost at each price, so students are told before they book or cancel.
        prices = data.get("prices") or []
        if not isinstance(prices, list) or not all(type(p) is int and p > 0 for p in prices):
            return jsonify({"error": "prices must be a list of whole cents"}), 400
        return jsonify({"cancellationFees": {str(p): cancellation_fees(p, percent) for p in set(prices)}, "payments": {
            payment["sessionId"]: {**{field: payment.get(field) for field in PUBLIC_FIELDS},
                                   "chargebackStatus": (payment.get("chargeback") or {}).get("status"),
                                   # Until then the student can cancel for a full refund.
                                   "coolingOffEndsAt": cooling_off_end(payment),
                                   # Paying a higher price for a reschedule.
                                   "reprice": ({field: reprices[payment["sessionId"]][field]
                                                for field in ("amount", "status", "repriceAt")}
                                               if payment["sessionId"] in reprices else None),
                                   "tip": tips.get(payment["sessionId"])}
            for payment in dao.get_payments(session_ids)
        }}), 200

    def _moderation_json():
        if not _signed_by("Moderation", app.config["MODERATION_SHARED_SECRET"]):
            return None
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else None

    @app.route("/internal/disputes", methods=["POST"])
    def open_dispute():
        """The moderation service holds a payment while its help ticket is open."""
        data = _moderation_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        if not all(isinstance(data.get(field), str) and data[field] for field in ("sessionId", "userId", "ticketId")):
            return jsonify({"error": "sessionId, userId and ticketId are required"}), 400
        payment = dao.open_dispute(data["sessionId"], data["userId"], data["ticketId"], datetime.now(timezone.utc))
        if payment is None:
            return jsonify({"error": "This payment cannot be disputed now."}), 409
        details = {field: payment[field] for field in (
            "sessionId", "tutorId", "studentId", "amount", "disputeKind", "disputeTicketId")}
        # When a complaint stops waiting for the tutor.
        return jsonify({**details, "answerBy": payment.get("complaintReviewEndsAt")}), 200

    @app.route("/internal/complaints/answer", methods=["POST"])
    def answer_complaint():
        """The tutor's answer to a complaint, which the moderation service has checked is theirs."""
        data = _moderation_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        session_id, ticket_id, accept = data.get("sessionId"), data.get("ticketId"), data.get("accept")
        if not isinstance(session_id, str) or not isinstance(ticket_id, str) or not isinstance(accept, bool):
            return jsonify({"error": "sessionId, ticketId and accept are required"}), 400
        if not dao.answer_complaint(session_id, ticket_id, accept):
            return jsonify({"error": "This complaint is no longer waiting for the tutor."}), 409
        return jsonify({"accepted": accept}), 200

    @app.route("/internal/disputes/resolve", methods=["POST"])
    def resolve_dispute():
        """An admin's decision: refund the student, refund part of the price, or pay the tutor."""
        data = _moderation_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        session_id, ticket_id, outcome = data.get("sessionId"), data.get("ticketId"), data.get("outcome")
        refund_amount = data.get("refundAmount")
        if not isinstance(session_id, str) or not isinstance(ticket_id, str) or outcome not in DISPUTE_OUTCOMES:
            return jsonify({"error": "sessionId, ticketId and outcome are required"}), 400
        found = dao.get_payments([session_id])
        late_cancellation = bool(found) and found[0].get("disputeKind") == "refund_dispute"
        if late_cancellation and outcome == "pay_tutor":
            return jsonify({"error": "A tutor gets at most half the price for a late cancellation."}), 400
        if outcome == "partial_refund":
            # For a late cancellation the student gets at least half back (decision 036).
            least = found[0]["amount"] - most_a_tutor_can_win(found[0]["amount"]) if late_cancellation else 1
            if not found or type(refund_amount) is not int or not least <= refund_amount < found[0]["amount"]:
                return jsonify({"error": "refundAmount is too small or too large", "least": least}), 400
        else:
            refund_amount = None
        if not dao.resolve_dispute(session_id, ticket_id, outcome, refund_amount, datetime.now(timezone.utc)):
            return jsonify({"error": "This dispute is not open, or was decided differently."}), 409
        return jsonify({"outcome": outcome, "refundAmount": refund_amount}), 200

    @app.route("/internal/refund-history", methods=["POST"])
    def refund_history():
        """For admins looking into a ticket: each person's refunds, complaints and chargebacks."""
        data = _moderation_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        user_ids = data.get("userIds")
        if not isinstance(user_ids, list) or not 0 < len(user_ids) <= 10 or not all(isinstance(u, str) for u in user_ids):
            return jsonify({"error": "userIds is required"}), 400
        since = (datetime.now(timezone.utc) - WINDOW).replace(microsecond=0).isoformat()
        return jsonify({"people": [history(dao.list_payments_of(user_id), user_id, since) for user_id in user_ids]}), 200

    def _tutor_request(*fields):
        """(body, error) for a dashboard request about the signed-in tutor."""
        data = _dashboard_json()
        if data is None:
            return None, (jsonify({"error": "Unauthorized"}), 401)
        if not all(isinstance(data.get(field), str) and data[field] for field in ("tutorId", *fields)):
            return None, (jsonify({"error": "Tutor details are missing"}), 400)
        return data, None

    @app.route("/payouts/summary", methods=["POST"])
    def payout_summary():
        data, error = _tutor_request()
        if error:
            return error
        now, tutor_id = datetime.now(timezone.utc), data["tutorId"]
        account = dao.get_account(tutor_id)
        if account:
            try:
                account["ready"] = check_account(dao, provider, account, now)
            except ProviderError as problem:
                app.logger.warning("Account check failed (%s)", problem)
        return jsonify(summary(dao, tutor_id, account, now)), 200

    @app.route("/payouts/account-link", methods=["POST"])
    def payout_account_link():
        """Where the tutor gives Stripe their details. Creates their account the first time."""
        data, error = _tutor_request("name", "email")
        if error:
            return error
        try:
            account = dao.get_account(data["tutorId"]) or dao.save_account(
                data["tutorId"], provider.create_account(data["tutorId"], data["name"], data["email"]))
            url = provider.account_link(account["accountId"], app.config["PUBLIC_BASE_URL"].rstrip("/") + "/dashboard")
        except ProviderError as problem:
            app.logger.warning("Account link failed (%s)", problem)
            return jsonify({"error": "Payout setup is unavailable right now. Try again soon."}), 502
        return jsonify({"url": url}), 200

    @app.route("/payouts", methods=["POST"])
    def take_money_out():
        """Pay the tutor early. `amount` is what they were shown."""
        data, error = _tutor_request()
        if error:
            return error
        if type(data.get("amount")) is not int:
            return jsonify({"error": "amount is required"}), 400
        payout = start_payout(dao, data["tutorId"], datetime.now(timezone.utc), expected=data["amount"])
        if payout is None:
            return jsonify({"error": "The amount you can take out has changed. Check it and try again."}), 409
        return jsonify({"status": payout["status"]}), 201

    @app.route("/test/automatic-payout", methods=["POST"])
    def automatic_payout_now():
        """Test button: make the monthly payout without waiting for the 15th. Only in development."""
        if not app.config["DEV_MODE"]:
            return jsonify({"error": "Not found"}), 404
        data, error = _tutor_request()
        if error:
            return error
        if start_payout(dao, data["tutorId"], datetime.now(timezone.utc), automatic=True) is None:
            return jsonify({"error": "There is nothing to pay out."}), 409
        return jsonify({"status": "pending"}), 201

    @app.route("/test/skip-dispute-period", methods=["POST"])
    def skip_dispute_period():
        """Test button: end the dispute period now. Only in development."""
        if not app.config["DEV_MODE"]:
            return jsonify({"error": "Not found"}), 404
        data = _dashboard_json()
        if data is None:
            return jsonify({"error": "Unauthorized"}), 401
        session_id, user_id = data.get("sessionId"), data.get("userId")
        if not isinstance(session_id, str) or not isinstance(user_id, str):
            return jsonify({"error": "sessionId and userId are required"}), 400
        if not dao.skip_dispute_period(session_id, user_id, datetime.now(timezone.utc)):
            return jsonify({"error": "This session has no dispute period to skip."}), 409
        return jsonify({"status": "payout_due"}), 200

    def _handle_payment_event(event):
        """Only records the payment. worker.py books the session, so a slow service cannot hold up the webhook.

        Returns False if the event should be sent again later.
        """
        now = datetime.now(timezone.utc)
        if event.type == "chargeback.opened":
            payment = dao.chargeback_opened(event.provider_payment_id, event.chargeback_id, event.amount, event.reason, now)
            if payment is None:
                # Stripe tries again for days, in case the payment is recorded later.
                app.logger.warning("Chargeback %s does not match a payment", event.chargeback_id)
                return False
            # Every chargeback flags the student for their college's admins.
            dao.save_alert({"key": f"chargeback-{event.chargeback_id}", "kind": "chargeback",
                            "people": [payment["studentId"], payment["tutorId"]], "count": 1,
                            "sessionIds": [payment.get("tipFor") or payment["sessionId"]],
                            "collegeId": payment.get("collegeId"),
                            # The first person is the student, who is put under review.
                            "chargeback": {"amount": event.amount, "reason": event.reason,
                                           "tip": payment.get("kind") == "tip",
                                           "paidOut": payment["chargeback"]["paidOut"]}}, now)
            return True
        if event.type == "chargeback.closed":
            if dao.chargeback_closed(event.chargeback_id, event.won, now) is None:
                app.logger.info("Chargeback %s was already closed or is unknown", event.chargeback_id)
            return True
        if event.type != "payment.succeeded":
            return True
        if not event.session_id or not event.provider_payment_id or not dao.mark_paid(
                event.session_id, event.provider_payment_id, now):
            app.logger.warning("Payment event %s does not match a session", event.id)
        elif event.session_id.startswith(TIP_PREFIX):
            tip = next(iter(dao.get_payments([event.session_id])), None)
            # A second payment for the same tip is refunded, so only the first is told about.
            if tip and tip.get("providerPaymentId") == event.provider_payment_id:
                dao.queue_notification(f"tip:{tip['sessionId']}", "tip_received", tip["tutorId"], "tutor",
                                       {"amount": euro(tip["amount"]), **session_when(tip.get("startTime"))}, now)
        return True

    @app.route("/webhooks/<provider_name>", methods=["POST"])
    def payment_webhook(provider_name):
        if provider_name != provider.name:
            return jsonify({"error": "Not found"}), 404
        try:
            event = provider.read_webhook(request.get_data(), request.headers)
        except InvalidWebhook:
            return jsonify({"error": "Invalid webhook"}), 400

        # Marked after handling, so an event that fails is handled when it is sent again.
        if not dao.event_handled(provider.name, event.id):
            if not _handle_payment_event(event):
                return jsonify({"error": "Not ready for this event yet"}), 409
            dao.mark_event_handled(provider.name, event.id, event.type)
        return jsonify({"received": True}), 200

    return app
