import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote

import requests
from flask import Blueprint, abort, current_app, g, jsonify, redirect, render_template

from ..notification_handler import send_ticket_update_notification
from ..users_client import login_required, open_upstream, upstream_request
from .account import can_manage_college, is_platform_admin
from .platform import SignedOut, fetch

bp = Blueprint("help_tickets", __name__)


@bp.get("/help")
@login_required
def help_page():
    """Raise a ticket and follow its replies. Admins work on tickets at /tickets."""
    if is_platform_admin(g.user):
        return redirect("/tickets")  # nobody above them to ask
    manages_college = can_manage_college(g.user)
    return render_template(
        "help.html",
        user=g.user,
        can_manage_college=manages_college,
        can_ask=bool(g.user.get("college_id")),
        helpers="platform admins" if manages_college else "your college admins",
    )


@bp.get("/tickets")
@login_required
def tickets_page():
    """Every ticket the admin can see: their college's, or all colleges' for platform admins."""
    platform = is_platform_admin(g.user)
    if not platform and not can_manage_college(g.user):
        abort(403)
    college_names = {}
    if platform:
        # Tickets only hold college IDs. Without the names the page still works.
        try:
            colleges = fetch("COLLEGE_API_URL", "/platform/colleges", "colleges")
        except SignedOut:
            return redirect("/login")
        college_names = {college.get("id"): college.get("name") for college in colleges or []}
    return render_template(
        "tickets.html",
        user=g.user,
        can_manage_college=can_manage_college(g.user),
        ticket_scope="platform" if platform else "college",
        college_names=college_names,
    )


def _fetch_json(base_url_key, path):
    """Read JSON from another service with the caller's session. Returns None on 404."""
    try:
        with open_upstream(upstream_request(base_url_key, path)) as response:
            return json.load(response)
    except HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        abort(502)
    except (URLError, OSError, ValueError):
        abort(502)


def _requester_is_student(requester_id):
    """Only requesters with the student role get ticket notifications. Tutors also have it, so they do."""
    profile = _fetch_json("USERS_API_URL", f"/users/{quote(requester_id, safe='')}")
    user = profile.get("user") if isinstance(profile, dict) else None
    roles = user.get("roles") if isinstance(user, dict) else None
    return isinstance(roles, list) and "student" in roles


@bp.post("/help-tickets/<ticket_id>/notify")
@login_required
def notify_ticket_update(ticket_id):
    """Notify a student after an admin changes their help ticket's status or replies to it.

    Moderation makes the change first; this route only sends the notification. The recipient is
    the requester stored on the ticket.
    """
    ticket = _fetch_json("MODERATION_API_URL", f"/help-tickets/{quote(ticket_id, safe='')}")
    if not isinstance(ticket, dict):
        abort(404, "Help ticket not found.")
    if not ticket.get("canAct"):
        abort(403, "Only the admins handling this ticket can notify its requester.")
    if ticket.get("level") != "college" or ticket.get("escalatedAt"):
        return jsonify(sent=False), 200

    requester_id = ticket.get("requesterId")
    if not isinstance(requester_id, str) or not requester_id.strip():
        abort(502, "Moderation returned a ticket without a requester.")
    if not _requester_is_student(requester_id):
        return jsonify(sent=False), 200

    try:
        send_ticket_update_notification(
            "ticket_updated",
            recipient_id=requester_id,
            actor_id=g.user["id"],
            actor_name=g.user.get("username", g.user["id"]),
            ticket_id=ticket["id"],
        )
    except (requests.RequestException, ValueError) as error:
        current_app.logger.warning(
            "Could not send ticket notification (%s).", type(error).__name__
        )
        abort(502, "Could not send the ticket notification.")
    return jsonify(sent=True), 202
