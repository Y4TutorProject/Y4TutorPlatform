import uuid
from datetime import datetime, timedelta, timezone

from flask import jsonify, request

from moderation_svc.models.HelpTicket import HelpTicket
from types import SimpleNamespace

from moderation_svc.accounts_client import AccountsUnavailable
from moderation_svc.payments_client import PaymentRefused, PaymentsUnavailable
from moderation_svc.sanctions import save_session_notices
from moderation_svc.sessions_client import SessionsUnavailable
from moderation_svc.objects.TicketLevel import TicketLevel
from moderation_svc.objects.TicketStatus import ACTIVE_STATUSES, TicketStatus
from moderation_svc.tickets import MAX_NOTE_LENGTH, NEXT_STATUSES
from moderation_svc.users_auth import AuthenticationError

MAX_SUBJECT_LENGTH = 120
MAX_MESSAGE_LENGTH = 2000
# Most help tickets one person can open in an hour.
HELP_TICKET_LIMIT = 10
HELP_TICKET_WINDOW = timedelta(hours=1)
# Who an automatic ticket is from. No account has this ID.
AUTOMATIC = "automatic"
ALERT_KINDS = ("person", "pair", "chargeback")
# What an admin can decide for a student under review after a chargeback.
ACCOUNT_OUTCOMES = ("reinstate", "close")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _text(data, field, limit, required=True):
    """Return a trimmed string from the request body, or an error message."""
    value = data.get(field) if isinstance(data, dict) else None
    if value is None and not required:
        return "", None
    if value is not None and not isinstance(value, str):
        return None, f"{field} must be a string"
    value = (value or "").strip()
    if required and not value:
        return None, f"{field} is required"
    if len(value) > limit:
        return None, f"{field} must be {limit} characters or fewer"
    return value, None


def register_help_ticket_routes(app, dao, auth, payments, sessions, accounts):
    """Tickets people raise themselves: students with their college admins, college admins with platform admins.

    Admins work on them the same way as tickets made from reports (tickets.py).
    """

    def _user(write=False):
        """The signed-in user. Writes also check the users CSRF token."""
        cookie, user_agent = request.cookies.get("tutor_session"), request.headers.get("User-Agent", "")
        if write:
            return auth.verify(cookie, user_agent, request.headers.get("X-CSRFToken"))
        return auth.authenticate(cookie, user_agent)

    def _is_platform_admin(user):
        return "platform_admin" in (user.get("roles") or [])

    def _is_college_admin(user):
        return "college_admin" in (user.get("roles") or []) and bool(user.get("college_id"))

    def _can_act(user, ticket):
        """Whether this admin works on the ticket. Escalated tickets are read-only for colleges."""
        if _with_tutor(ticket):
            return False
        if ticket.level == TicketLevel.PLATFORM:
            return _is_platform_admin(user)
        return _is_admin_of(user, ticket)

    def _is_admin_of(user, ticket):
        return (_is_college_admin(user) and not _is_platform_admin(user)
                and ticket.collegeId == user["college_id"])

    def _sees_as_admin(user, ticket):
        """Platform admins see every ticket. A college keeps sight of ones it escalated, but a ticket
        its own admin raised is only seen as the requester, without notes.
        """
        if _with_tutor(ticket):
            return False
        return _is_platform_admin(user) or _can_act(user, ticket) or (ticket.escalatedAt is not None and _is_admin_of(user, ticket))

    def _is_party(user, ticket):
        """The person who raised it, or for a session dispute either person in the session."""
        return ticket.requesterId == user["id"] or bool(
            ticket.payment and user["id"] in (ticket.payment["tutorId"], ticket.payment["studentId"]))

    def _with_tutor(ticket):
        """A complaint the tutor has not answered yet. Admins do not see it until they reject it."""
        return bool(ticket.payment and ticket.payment.get("stage") == "tutor")

    def _find(user, ticket_id):
        """The ticket, if this user is part of it or sees it as an admin."""
        ticket = dao.get_help_ticket(ticket_id)
        if ticket and (_is_party(user, ticket) or _sees_as_admin(user, ticket)):
            return ticket
        return None

    def _not_found():
        return jsonify({"error": "Help ticket not found"}), 404

    def _finished(ticket):
        return jsonify({"error": f"Ticket is already {ticket.status.value}"}), 409

    def _to_change(ticket_id):
        """Load a ticket the admin may change, or return an error response."""
        user = _user(write=True)
        ticket = _find(user, ticket_id)
        if ticket is None:
            return user, None, _not_found()
        if not _can_act(user, ticket):
            return user, None, (jsonify({"error": "Only the admins handling this ticket can change it"}), 403)
        if ticket.status not in ACTIVE_STATUSES:
            return user, None, _finished(ticket)
        return user, ticket, None

    def _save(user, ticket, changes, code=200, **added):
        """Save a change and return the ticket, or 409 if someone else finished or escalated it first."""
        updated = dao.update_help_ticket(ticket, changes, **added)
        if updated is None:
            return jsonify({"error": "This ticket has just been changed. Open it again."}), 409
        return jsonify(_detail(user, updated)), code

    def _entry(user, text, now):
        return {"authorId": user["id"], "authorUsername": user.get("username"), "text": text, "createdAt": now}

    def _detail(user, ticket):
        """The ticket with its messages. Internal notes are only for admins, never the requester.

        For a dispute or an automatic ticket, admins also get each person's refund history.
        """
        detail = {**ticket.to_dict(), "canAct": _can_act(user, ticket)}
        if not _sees_as_admin(user, ticket):
            del detail["notes"]
            return detail
        people = []
        if ticket.payment:
            detail["payment"] = {**ticket.payment, "tutorUsername": _name(ticket.payment["tutorId"]),
                                 "studentUsername": _name(ticket.payment["studentId"])}
            people = [ticket.payment["studentId"], ticket.payment["tutorId"]]
        elif ticket.automatic:
            people = ticket.automatic["people"]
        if people:
            detail["history"] = _history(people)
        return detail

    def _history(people):
        """[{userId, username, ...}] from payments, or None if it did not answer."""
        try:
            found = payments.refund_history(people)
        except (PaymentsUnavailable, PaymentRefused) as problem:
            app.logger.warning("Refund history failed (%s)", problem)
            return None
        return [{**person, "username": _name(person["userId"])} for person in found]

    def _name(user_id):
        """A name for the admin to read, looked up with their own session. None if it cannot be."""
        try:
            code, body = auth.check_can_moderate(
                request.cookies.get("tutor_session"), request.headers.get("User-Agent", ""), user_id)
        except AuthenticationError:
            return None
        return (body.get("user") or {}).get("username") if code == 200 else None

    @app.route('/help-tickets', methods=['POST'])
    def open_help_ticket():
        """Open a help ticket. The user's role decides who answers it, not the request."""
        user = _user(write=True)
        if _is_platform_admin(user):
            return jsonify({"error": "Platform administrators cannot open help tickets"}), 403
        if not user.get("college_id"):
            return jsonify({"error": "Your account needs a college before you can ask for help"}), 403
        data = request.get_json(silent=True)
        subject, error = _text(data, "subject", MAX_SUBJECT_LENGTH)
        if error:
            return jsonify({"error": error}), 400
        text, error = _text(data, "message", MAX_MESSAGE_LENGTH)
        if error:
            return jsonify({"error": error}), 400
        since = (datetime.now(timezone.utc) - HELP_TICKET_WINDOW).isoformat()
        if dao.count_help_tickets_since(user["id"], since) >= HELP_TICKET_LIMIT:
            return jsonify({"error": "You have opened too many help tickets. Try again later."}), 429

        now = _now()
        ticket = HelpTicket({
            "id": str(uuid.uuid4()),
            "requesterId": user["id"],
            "requesterUsername": user.get("username"),
            "collegeId": user["college_id"],
            "level": (TicketLevel.PLATFORM if _is_college_admin(user) else TicketLevel.COLLEGE).value,
            "subject": subject,
            "status": TicketStatus.OPEN.value,
            "messages": [{**_entry(user, text, now), "fromAdmin": False}],
            "createdAt": now,
            "updatedAt": now,
        })
        dao.add_help_ticket(ticket)
        return jsonify(_detail(user, ticket)), 201

    @app.route('/help-tickets/session-disputes', methods=['POST'])
    def open_session_dispute():
        """A student complains about a session, or a tutor disputes a late cancellation after the 14-day
        cooling-off period, asking for part of the payment (decision 036).

        The payment is held until an admin resolves the ticket. Raising it again returns the same ticket.
        """
        user = _user(write=True)
        if _is_platform_admin(user) or not user.get("college_id"):
            return jsonify({"error": "Your account needs a college before you can raise a dispute"}), 403
        data = request.get_json(silent=True)
        session_id = data.get("sessionId") if isinstance(data, dict) else None
        if not isinstance(session_id, str) or not session_id:
            return jsonify({"error": "sessionId is required"}), 400
        text, error = _text(data, "message", MAX_MESSAGE_LENGTH)
        if error:
            return jsonify({"error": error}), 400
        try:
            payment = payments.open_dispute(session_id, user["id"], str(uuid.uuid4()))
        except PaymentRefused:
            return jsonify({"error": "This session can no longer be disputed."}), 409
        except PaymentsUnavailable as problem:
            app.logger.warning("Opening a dispute failed (%s)", problem)
            return jsonify({"error": "Disputes are unavailable right now. Try again soon."}), 503
        existing = dao.get_help_ticket(payment["disputeTicketId"])
        if existing:
            return jsonify(_detail(user, existing)), 200
        complaint = payment["disputeKind"] == "complaint"
        now = _now()
        ticket = HelpTicket({
            "id": payment["disputeTicketId"],
            "requesterId": user["id"],
            "requesterUsername": user.get("username"),
            "collegeId": user["college_id"],
            "level": TicketLevel.COLLEGE.value,
            "subject": "Complaint about a session" if complaint else "Tutor disputes a cancellation refund",
            "status": TicketStatus.OPEN.value,
            "messages": [{**_entry(user, text, now), "fromAdmin": False}],
            "payment": {"sessionId": session_id, "kind": payment["disputeKind"], "tutorId": payment["tutorId"],
                        "studentId": payment["studentId"], "amount": payment["amount"],
                        "stage": "tutor" if complaint else "admins", "answerBy": payment.get("answerBy")},
            "createdAt": now,
            "updatedAt": now,
        })
        dao.add_help_ticket(ticket)
        return jsonify(_detail(user, ticket)), 201

    @app.route('/help-tickets/session-disputes/answer', methods=['POST'])
    def answer_complaint():
        """The tutor accepts a complaint, refunding the student in full, or rejects it with a reason for the admins."""
        user = _user(write=True)
        data = request.get_json(silent=True)
        session_id = data.get("sessionId") if isinstance(data, dict) else None
        accept = data.get("accept") if isinstance(data, dict) else None
        if not isinstance(session_id, str) or not isinstance(accept, bool):
            return jsonify({"error": "sessionId and accept are required"}), 400
        text, error = _text(data, "message", MAX_MESSAGE_LENGTH, required=not accept)
        if error:
            return jsonify({"error": error}), 400
        ticket = dao.find_session_complaint(session_id)
        if ticket is None or ticket.payment["tutorId"] != user["id"]:
            return _not_found()
        if not _with_tutor(ticket) or ticket.status not in ACTIVE_STATUSES:
            return jsonify({"error": "This complaint has already been answered."}), 409
        try:
            payments.answer_complaint(session_id, ticket.id, accept)
        except PaymentRefused:
            return jsonify({"error": "This complaint has already been answered."}), 409
        except PaymentsUnavailable as problem:
            app.logger.warning("Answering a complaint failed (%s)", problem)
            return jsonify({"error": "Disputes are unavailable right now. Try again soon."}), 503
        now = _now()
        stage = {**ticket.payment, "stage": "admins"}
        if accept:
            changes = {"payment": stage, "status": TicketStatus.RESOLVED.value, "updatedAt": now, "resolution": {
                "byId": user["id"], "byUsername": user.get("username"), "at": now, "byTutor": True,
                "payment": {"outcome": "refund", "refundAmount": None}}}
        else:
            changes = {"payment": stage, "updatedAt": now}
        message = {**_entry(user, text, now), "fromAdmin": False} if text else None
        return _save(user, ticket, changes, message=message)

    @app.route('/internal/session-disputes/unanswered', methods=['POST'])
    def complaint_unanswered():
        """Payments closes a complaint the tutor did not answer in 24 hours, then refunds the student."""
        data = request.get_json(silent=True)
        ticket = dao.get_help_ticket(data.get("ticketId")) if isinstance(data, dict) and isinstance(data.get("ticketId"), str) else None
        if ticket is None or not ticket.payment:
            # A ticket that was never saved has nothing to close, so the student can still be refunded.
            return jsonify({"closed": False}), 200
        if _with_tutor(ticket) and ticket.status in ACTIVE_STATUSES:
            now = _now()
            dao.update_help_ticket(ticket, {
                "payment": {**ticket.payment, "stage": "admins"}, "status": TicketStatus.RESOLVED.value, "updatedAt": now,
                "resolution": {"byId": None, "byUsername": None, "at": now, "tutorDidNotAnswer": True,
                               "payment": {"outcome": "refund", "refundAmount": None}}})
        return jsonify({"closed": True}), 200

    @app.route('/internal/refund-alerts', methods=['POST'])
    def refund_alert():
        """Payments asks admins to look at a pattern of refunds, or a chargeback. Sending it again opens nothing new."""
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get("id"), str) or data.get("kind") not in ALERT_KINDS:
            return jsonify({"error": "id and kind are required"}), 400
        people, session_ids, count = data.get("people"), data.get("sessionIds"), data.get("count")
        if (not isinstance(people, list) or not people or not all(isinstance(p, str) for p in people)
                or not isinstance(session_ids, list) or type(count) is not int):
            return jsonify({"error": "people, sessionIds and count are required"}), 400
        if dao.get_help_ticket(data["id"]):
            return jsonify({"opened": False}), 200
        college_id = data.get("collegeId") if isinstance(data.get("collegeId"), str) else None
        chargeback = data.get("chargeback") if isinstance(data.get("chargeback"), dict) else None
        under_review = None
        if data["kind"] == "chargeback":
            # The student cannot use their account until an admin decides. Payments tries again if this fails.
            under_review = people[0]
            try:
                accounts.put_under_review(under_review)
                # Their upcoming sessions wait for the outcome. Closing the account refunds them.
                sessions.hold_upcoming(under_review, data["id"])
            except (AccountsUnavailable, SessionsUnavailable) as problem:
                app.logger.warning("Could not put an account under review (%s)", problem)
                return jsonify({"error": "The account could not be put under review"}), 503
        subject, text = _alert_text(data["kind"], count, chargeback)
        now = _now()
        dao.add_help_ticket(HelpTicket({
            "id": data["id"], "requesterId": AUTOMATIC, "requesterUsername": "Automatic check",
            "collegeId": college_id,
            # Without a college, only platform admins can see it.
            "level": (TicketLevel.COLLEGE if college_id else TicketLevel.PLATFORM).value,
            "subject": subject, "status": TicketStatus.OPEN.value,
            "messages": [{"authorId": AUTOMATIC, "authorUsername": "Automatic check", "fromAdmin": False,
                          "text": text, "createdAt": now}],
            "automatic": {"kind": data["kind"], "people": people, "count": count,
                          "sessionIds": [s for s in session_ids if isinstance(s, str)], "chargeback": chargeback,
                          "underReview": under_review},
            "createdAt": now, "updatedAt": now,
        }))
        return jsonify({"opened": True}), 200

    def _alert_text(kind, count, chargeback):
        cost = "Each refund costs the platform Stripe's card fee."
        if kind == "pair":
            return ("Refunds between the same student and tutor",
                    f"This student and tutor have had {count} refunds or chargebacks together in the last 30 days. "
                    f"This can mean they book here and then pay each other outside the platform. {cost} "
                    "Check both people's history below.")
        if kind == "person":
            return ("Frequent refunds for one person",
                    f"This person has had {count} refunds or chargebacks in the last 30 days, as a student or a tutor. "
                    f"{cost} Check their history below.")
        euro = f"€{(chargeback or {}).get('amount', 0) / 100:.2f}"
        what = "a tip" if (chargeback or {}).get("tip") else "a session payment"
        owed = (" The tutor was already paid, so if the bank sides with the student it comes off the tutor's next payouts."
                if (chargeback or {}).get("paidOut") else " The tutor's money for it is held until the bank decides.")
        return ("Chargeback: a student's bank took back a payment",
                f"The student's bank is taking back {what} of {euro} (reason: {(chargeback or {}).get('reason') or 'not given'}). "
                f"The student's account is under review, so they cannot use it until this ticket is resolved, "
                f"and they are flagged in their history.{owed} The platform pays Stripe's dispute fee. "
                "Send evidence from the Stripe dashboard before its deadline. To resolve this ticket, let the "
                "student back in, or close their account, which cancels and refunds their upcoming sessions.")

    @app.route('/help-tickets', methods=['GET'])
    def list_help_tickets():
        """Tickets the user raised, or with view=queue every one an admin can open, without messages or notes."""
        user = _user()
        view = request.args.get("view", "mine")
        if view not in ("mine", "queue"):
            return jsonify({"error": "view must be mine or queue"}), 400
        status = request.args.get("status")
        if status is not None and status not in {s.value for s in TicketStatus}:
            return jsonify({"error": f"status must be one of: {', '.join(s.value for s in TicketStatus)}"}), 400
        if view == "mine":
            query = {"$or": [{"requesterId": user["id"]}, {"payment.tutorId": user["id"]}, {"payment.studentId": user["id"]}]}
        elif _is_platform_admin(user):
            query = {}
        elif _is_college_admin(user):
            query = {"collegeId": user["college_id"],
                     "$or": [{"level": TicketLevel.COLLEGE.value}, {"escalatedAt": {"$ne": None}},
                             {"requesterId": user["id"]}]}
        else:
            raise AuthenticationError("Administrator access required.", 403)
        if view == "queue":
            query = {"$and": [query, {"payment.stage": {"$ne": "tutor"}}]}
        if status is not None:
            query["status"] = status
        return jsonify({"tickets": [
            {key: value for key, value in ticket.to_dict().items() if key not in ("messages", "notes")}
            for ticket in dao.list_help_tickets(query)
        ]}), 200

    @app.route('/help-tickets/<ticket_id>', methods=['GET'])
    def get_help_ticket(ticket_id):
        """One ticket with its messages, for the person who raised it and the admins who handle it."""
        user = _user()
        ticket = _find(user, ticket_id)
        return (jsonify(_detail(user, ticket)), 200) if ticket else _not_found()

    @app.route('/help-tickets/<ticket_id>/replies', methods=['POST'])
    def reply_to_help_ticket(ticket_id):
        """Add a reply, which both the requester and the admins see."""
        user = _user(write=True)
        ticket = _find(user, ticket_id)
        if ticket is None:
            return _not_found()
        is_requester = _is_party(user, ticket)
        if not is_requester and not _can_act(user, ticket):
            return jsonify({"error": "Only the admins handling this ticket can reply"}), 403
        if ticket.status not in ACTIVE_STATUSES:
            return _finished(ticket)
        text, error = _text(request.get_json(silent=True), "message", MAX_MESSAGE_LENGTH)
        if error:
            return jsonify({"error": error}), 400
        now = _now()
        return _save(user, ticket, {"updatedAt": now}, 201,
                     message={**_entry(user, text, now), "fromAdmin": not is_requester})

    @app.route('/help-tickets/<ticket_id>/notes', methods=['POST'])
    def add_help_note(ticket_id):
        """Add an internal note. Only admins see notes."""
        user, ticket, error = _to_change(ticket_id)
        if error:
            return error
        text, message = _text(request.get_json(silent=True), "note", MAX_NOTE_LENGTH)
        if message:
            return jsonify({"error": message}), 400
        now = _now()
        return _save(user, ticket, {"updatedAt": now}, 201, note=_entry(user, text, now))

    @app.route('/help-tickets/<ticket_id>/status', methods=['POST'])
    def change_help_status(ticket_id):
        """Move a ticket on: in_progress, resolved or dismissed. Resolved and dismissed are final."""
        user, ticket, error = _to_change(ticket_id)
        if error:
            return error
        data = request.get_json(silent=True)
        status = data.get("status") if isinstance(data, dict) else None
        if status not in [s.value for s in NEXT_STATUSES] or status == ticket.status.value:
            return jsonify({"error": "status must be in_progress, resolved or dismissed"}), 400
        text, message = _text(data, "note", MAX_NOTE_LENGTH, required=False)
        if message:
            return jsonify({"error": message}), 400
        now = _now()
        changes = {"status": status, "updatedAt": now}
        if status != TicketStatus.IN_PROGRESS.value:
            changes["resolution"] = {"byId": user["id"], "byUsername": user.get("username"), "at": now}
        if ticket.payment and status != TicketStatus.IN_PROGRESS.value:
            decision, error = _decide_payment(ticket, data, status)
            if error:
                return error
            changes["resolution"]["payment"] = decision
        if (ticket.automatic or {}).get("underReview") and status != TicketStatus.IN_PROGRESS.value:
            decision, error = _decide_account(ticket, data, status)
            if error:
                return error
            changes["resolution"].update(decision)
        return _save(user, ticket, changes, note=_entry(user, text, now) if text else None)

    def _decide_payment(ticket, data, status):
        """Carry out the admin's decision on a held payment before the ticket is closed.

        Returns (decision, None) or (None, error response). Safe to repeat if saving the ticket fails.
        """
        if status == TicketStatus.DISMISSED.value:
            return None, (jsonify({"error": "Decide what happens to the payment, then resolve the ticket"}), 400)
        outcome, refund_amount = data.get("paymentOutcome"), data.get("refundAmount")
        if outcome not in ("refund", "partial_refund", "pay_tutor"):
            return None, (jsonify({"error": "paymentOutcome must be refund, partial_refund or pay_tutor"}), 400)
        if outcome != "partial_refund":
            refund_amount = None
        elif type(refund_amount) is not int or not 0 < refund_amount < ticket.payment["amount"]:
            return None, (jsonify({"error": "The partial refund must be more than nothing and less than the price"}), 400)
        try:
            payments.resolve_dispute(ticket.payment["sessionId"], ticket.id, outcome, refund_amount)
        except PaymentRefused as problem:
            return None, (jsonify({"error": f"The payment could not be changed: {problem}"}), 409)
        except PaymentsUnavailable as problem:
            app.logger.warning("Resolving a dispute failed (%s)", problem)
            return None, (jsonify({"error": "Payments are unavailable right now. The ticket was not changed."}), 503)
        return {"outcome": outcome, "refundAmount": refund_amount}, None

    def _decide_account(ticket, data, status):
        """Let a student under review back in, or close their account, before the ticket is closed.

        Closing bans the account and cancels their upcoming sessions, which refunds them. The users
        service only lets platform admins ban. Returns (decision, None) or (None, error response).
        Safe to repeat if a later step fails.
        """
        if status == TicketStatus.DISMISSED.value:
            return None, (jsonify({"error": "Decide what happens to the student's account, then resolve the ticket"}), 400)
        outcome = data.get("accountOutcome")
        if outcome not in ACCOUNT_OUTCOMES:
            return None, (jsonify({"error": "accountOutcome must be reinstate or close"}), 400)
        student = ticket.automatic["underReview"]
        if outcome == "reinstate":
            # Before the account opens again, so they are asked about each held session when they sign in.
            try:
                sessions.release_holds(student)
            except SessionsUnavailable as problem:
                app.logger.warning("Could not release held sessions for ticket %s: %s", ticket.id, problem)
                return None, (jsonify({"error": "Their held sessions could not be released. Try again soon."}), 502)
        cookie, user_agent = request.cookies.get("tutor_session"), request.headers.get("User-Agent", "")
        code, body = auth.change_account(cookie, user_agent, request.headers.get("X-CSRFToken"), student,
                                         "reinstate" if outcome == "reinstate" else "ban")
        # 409 when reinstating someone already let back in, from the restricted list.
        if code != 200 and not (outcome == "reinstate" and code == 409):
            reason = body.get("error") or "The account could not be changed"
            return None, (jsonify({"error": f"Ticket not changed: {reason}"}), code if code in (403, 404) else 502)
        cancelled = []
        if outcome == "close":
            try:
                cancelled = sessions.cancel_upcoming(student, ticket.id, tutor_only=False)
            except SessionsUnavailable as problem:
                app.logger.warning("Could not cancel sessions for ticket %s: %s", ticket.id, problem)
                return None, (jsonify({"error": "The account was closed, but their upcoming sessions could not be "
                                                "cancelled. Resolve the ticket again to finish."}), 502)
            save_session_notices(dao, SimpleNamespace(reportedUserId=student, reportedUsername=_name(student)), cancelled)
        return {"account": outcome, "cancelledSessions": len(cancelled)}, None

    @app.route('/help-tickets/<ticket_id>/escalate', methods=['POST'])
    def escalate_help_ticket(ticket_id):
        """A college admin passes a ticket to platform admins."""
        user, ticket, error = _to_change(ticket_id)
        if error:
            return error
        if ticket.level != TicketLevel.COLLEGE:
            return jsonify({"error": "Only college tickets can be escalated"}), 400
        text, message = _text(request.get_json(silent=True), "note", MAX_NOTE_LENGTH, required=False)
        if message:
            return jsonify({"error": message}), 400
        now = _now()
        return _save(user, ticket, {"level": TicketLevel.PLATFORM.value, "escalatedAt": now, "updatedAt": now},
                     note=_entry(user, text, now) if text else None)
