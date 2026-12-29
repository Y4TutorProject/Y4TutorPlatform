import uuid
from datetime import datetime, timezone

from flask import jsonify, request
from pymongo.errors import DuplicateKeyError

from moderation_svc.models.Ticket import Ticket
from moderation_svc.objects.TicketLevel import TicketLevel
from moderation_svc.objects.TicketStatus import ACTIVE_STATUSES, TicketStatus
from moderation_svc.sanctions import (
    ACCOUNT_CHANGES,
    CANCELS_SESSIONS,
    MESSAGE_ACTIONS,
    action_from_request,
    find_username,
    save_sanction,
    save_session_notices,
)
from moderation_svc.reviews_client import ReviewsUnavailable
from moderation_svc.sessions_client import SessionsUnavailable
from moderation_svc.users_auth import admin_college

MAX_NOTE_LENGTH = 2000
# What a ticket shows about the reported user's other tickets.
HISTORY_FIELDS = ("id", "collegeId", "status", "reportCount", "reasons", "resolution", "createdAt")
# The statuses an admin can move an active ticket to.
NEXT_STATUSES = {TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED, TicketStatus.DISMISSED}


def _now():
    return datetime.now(timezone.utc).isoformat()


def add_report_to_ticket(dao, report):
    """Join a new report to its target's active ticket, or open a ticket for it (YGPT-105).

    A report with a college goes to that college's admins; one without goes to
    platform admins (YGPT-106). Returns the ticket ID.
    """
    now = _now()
    ticket = dao.get_active_ticket(report.source.value, report.targetId)
    if ticket is None:
        ticket = Ticket({
            "id": str(uuid.uuid4()),
            "source": report.source.value,
            "targetId": report.targetId,
            "chatId": report.chatId,
            "reportedUserId": report.reportedUserId,
            "reportedUsername": report.reportedUsername,
            "collegeId": report.collegeId,
            "level": (TicketLevel.COLLEGE if report.collegeId else TicketLevel.PLATFORM).value,
            "status": TicketStatus.OPEN.value,
            "reportIds": [report.id],
            "reasons": [report.reason.value],
            "createdAt": now,
            "updatedAt": now,
        })
        try:
            dao.add_ticket(ticket)
            return ticket.id
        except DuplicateKeyError:
            # Another report about the same target opened a ticket at the same moment.
            ticket = dao.get_active_ticket(report.source.value, report.targetId)
    dao.add_report_to_ticket(ticket.id, report.id, report.reason.value, now)
    return ticket.id


def can_hide_review(ticket):
    """A ticket about one reported review, which an admin can hide when resolving it. Automatic
    tickets about many reviews have a target like "low_ratings:<user>" instead."""
    return ticket.source.value == "review" and ":" not in ticket.targetId


def register_ticket_routes(app, dao, auth, sessions, reviews=None):
    """Admin routes for viewing and working on tickets (YGPT-106 to YGPT-108)."""

    def _session():
        return request.cookies.get("tutor_session"), request.headers.get("User-Agent", "")

    def _admin(write=False):
        """The signed-in admin. Writes also check the users CSRF token."""
        cookie, user_agent = _session()
        user = (auth.verify(cookie, user_agent, request.headers.get("X-CSRFToken")) if write
                else auth.authenticate(cookie, user_agent))
        return user, admin_college(user)

    def _can_view(college, ticket):
        """College admins see all their college's tickets; platform admins see every ticket."""
        return college is None or ticket.collegeId == college

    def _can_act(college, ticket):
        """Only whoever the ticket is with can change it: the college's admins, or platform admins once escalated."""
        if college is None:
            return ticket.level == TicketLevel.PLATFORM
        return ticket.collegeId == college and ticket.level == TicketLevel.COLLEGE

    def _ticket_to_change(ticket_id):
        """Load a ticket the admin may change, or return an error response."""
        user, college = _admin(write=True)
        ticket = dao.get_ticket(ticket_id)
        if ticket is None or not _can_view(college, ticket):
            return user, None, (jsonify({"error": "Ticket not found"}), 404)
        if not _can_act(college, ticket):
            holder = "the college's admins" if college is None else "platform admins"
            return user, None, (jsonify({"error": f"This ticket is with {holder}"}), 403)
        if ticket.status not in ACTIVE_STATUSES:
            return user, None, (jsonify({"error": f"Ticket is already {ticket.status.value}"}), 409)
        return user, ticket, None

    def _note(user, text):
        return {"authorId": user["id"], "authorUsername": user.get("username"), "text": text, "createdAt": _now()}

    def _note_text(data, required):
        text = (data.get("note") if isinstance(data, dict) else None) or ""
        if not isinstance(text, str):
            return None, "note must be a string"
        text = text.strip()
        if required and not text:
            return None, "note is required"
        if len(text) > MAX_NOTE_LENGTH:
            return None, f"note must be {MAX_NOTE_LENGTH} characters or fewer"
        return text, None

    def _add_missing_names(tickets):
        """Reports do not always include the reported person's name, so look up any that are missing."""
        names = {user_id: find_username(dao, auth, user_id)
                 for user_id in {ticket.reportedUserId for ticket in tickets if not ticket.reportedUsername}}
        for ticket in tickets:
            ticket.reportedUsername = ticket.reportedUsername or names[ticket.reportedUserId]

    @app.route('/tickets', methods=['GET'])
    def list_tickets():
        """Tickets for the admin: their college's, or every college's for platform admins."""
        _, college = _admin()
        status = request.args.get("status")
        if status is not None and status not in {s.value for s in TicketStatus}:
            return jsonify({"error": f"status must be one of: {', '.join(s.value for s in TicketStatus)}"}), 400
        tickets = dao.list_tickets(college_id=college, status=status)
        _add_missing_names(tickets)
        return jsonify({"tickets": [ticket.to_dict() for ticket in tickets]}), 200

    @app.route('/tickets/summary', methods=['GET'])
    def ticket_summary():
        """Active ticket counts per college, for the platform dashboard's college cards."""
        _, college = _admin()
        if college is not None:
            return jsonify({"error": "Platform administrator access required"}), 403
        counts = dao.count_active_tickets_by_college()
        no_college = counts.pop(None, {"open": 0, "escalated": 0})
        return jsonify({"colleges": counts, "noCollege": no_college["open"]}), 200

    @app.route('/tickets/<ticket_id>', methods=['GET'])
    def get_ticket(ticket_id):
        """One ticket with its reports, their message copies, and the reported user's other tickets.

        The history only holds tickets this admin can open (YGPT-112).
        """
        _, college = _admin()
        ticket = dao.get_ticket(ticket_id)
        if ticket is None or not _can_view(college, ticket):
            return jsonify({"error": "Ticket not found"}), 404
        _add_missing_names([ticket])
        reports = [report.to_dict() for report in dao.list_reports_by_ids(ticket.reportIds)]
        history = [{field: other.to_dict()[field] for field in HISTORY_FIELDS}
                   for other in dao.list_tickets_about(ticket.reportedUserId, college) if other.id != ticket.id]
        return jsonify({**ticket.to_dict(), "reports": reports, "history": history, "canAct": _can_act(college, ticket),
                        "canHideReview": can_hide_review(ticket)}), 200

    @app.route('/tickets/<ticket_id>/notes', methods=['POST'])
    def add_note(ticket_id):
        """Add an internal note. Only admins see notes."""
        user, ticket, error = _ticket_to_change(ticket_id)
        if error:
            return error
        text, message = _note_text(request.get_json(silent=True), required=True)
        if message:
            return jsonify({"error": message}), 400
        ticket.notes.append(_note(user, text))
        ticket.updatedAt = _now()
        dao.update_ticket(ticket)
        return jsonify(ticket.to_dict()), 201

    @app.route('/tickets/<ticket_id>/status', methods=['POST'])
    def change_status(ticket_id):
        """Move a ticket on: in_progress, resolved or dismissed (YGPT-107).

        Resolving can also act against the reported user (YGPT-113, YGPT-115). Resolved and dismissed are
        final, and close the ticket's reports so they can be reported again.
        """
        user, ticket, error = _ticket_to_change(ticket_id)
        if error:
            return error
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400
        try:
            status = TicketStatus(data.get("status"))
        except ValueError:
            status = None
        if status not in NEXT_STATUSES or status == ticket.status:
            return jsonify({"error": "status must be in_progress, resolved or dismissed"}), 400
        action, message = action_from_request(data)
        if message:
            return jsonify({"error": message}), 400
        if action and status != TicketStatus.RESOLVED:
            return jsonify({"error": "Only resolving a ticket can take action against the user"}), 400
        hide_review = data.get("hideReview", False)
        if not isinstance(hide_review, bool):
            return jsonify({"error": "hideReview must be true or false"}), 400
        if hide_review and (status != TicketStatus.RESOLVED or not can_hide_review(ticket)):
            return jsonify({"error": "Only resolving a ticket about a review can hide it"}), 400
        text, message = _note_text(data, required=False)
        if message:
            return jsonify({"error": message}), 400

        if hide_review:
            # First, so a ticket is never resolved as hidden while the review still shows.
            try:
                reviews.hide(ticket.targetId, ticket.id)
            except (ReviewsUnavailable, AttributeError) as error:
                app.logger.warning("Could not hide the review for ticket %s: %s", ticket.id, error)
                return jsonify({"error": "Ticket not changed: the review could not be hidden. Try again."}), 502

        muted_until, cancelled = None, []
        if action:
            # The users service decides whether this admin may act against the account.
            cookie, user_agent = _session()
            if action["type"] in ACCOUNT_CHANGES:
                code, body = auth.change_account(cookie, user_agent, request.headers.get("X-CSRFToken"),
                                                 ticket.reportedUserId, ACCOUNT_CHANGES[action["type"]])
            else:
                code, body = auth.check_can_moderate(cookie, user_agent, ticket.reportedUserId)
            if code != 200:
                reason = body.get("error") or "The action could not be completed"
                return jsonify({"error": f"Ticket not changed: {reason}"}), code if code in (403, 404, 409) else 502
            if action["type"] in CANCELS_SESSIONS:
                try:
                    cancelled = sessions.cancel_upcoming(ticket.reportedUserId, ticket.id,
                                                         tutor_only=action["type"] == "remove_tutor")
                except SessionsUnavailable as error:
                    # Leave the ticket open. Resolving it again repeats the same steps safely.
                    app.logger.warning("Could not cancel sessions for ticket %s: %s", ticket.id, error)
                    return jsonify({"error": "The account was changed, but their upcoming sessions could not be "
                                             "cancelled. Resolve the ticket again to finish."}), 502
                if cancelled:
                    ticket.reportedUsername = ticket.reportedUsername or find_username(dao, auth, ticket.reportedUserId)
                    save_session_notices(dao, ticket, cancelled)
            if action["type"] in MESSAGE_ACTIONS:
                muted_until = save_sanction(dao, ticket, action)

        now = _now()
        ticket.status = status
        ticket.updatedAt = now
        if text:
            ticket.notes.append(_note(user, text))
        if status in (TicketStatus.RESOLVED, TicketStatus.DISMISSED):
            ticket.resolution = {"byId": user["id"], "byUsername": user.get("username"),
                                 "action": action["type"] if action else None,
                                 "userMessage": action["message"] if action else None,
                                 "mutedUntil": muted_until,
                                 "cancelledSessions": len(cancelled),
                                 # Tickets resolved before warnings and mutes only have this.
                                 "suspendedUser": bool(action) and action["type"] == "suspend",
                                 "hiddenReview": hide_review, "at": now}
            dao.close_reports(ticket.reportIds)
        dao.update_ticket(ticket)
        return jsonify(ticket.to_dict()), 200

    @app.route('/tickets/<ticket_id>/escalate', methods=['POST'])
    def escalate(ticket_id):
        """A college admin passes a ticket to platform admins (YGPT-108)."""
        user, ticket, error = _ticket_to_change(ticket_id)
        if error:
            return error
        if ticket.level != TicketLevel.COLLEGE:
            return jsonify({"error": "Only college tickets can be escalated"}), 400
        text, message = _note_text(request.get_json(silent=True), required=False)
        if message:
            return jsonify({"error": message}), 400
        now = _now()
        ticket.level = TicketLevel.PLATFORM
        ticket.escalatedAt = now
        ticket.updatedAt = now
        if text:
            ticket.notes.append(_note(user, text))
        dao.update_ticket(ticket)
        return jsonify(ticket.to_dict()), 200
