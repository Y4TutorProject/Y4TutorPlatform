import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote

import requests
from flask import Blueprint, abort, current_app, g, redirect, render_template, request
from werkzeug.exceptions import HTTPException

from clean_text import clean_deep
from messaging_client import messaging_post
from sessions_client import payments_request, sessions_request
from users_client import login_required, open_upstream, upstream_request
from .account import can_manage_college
from .messaging import add_chat_usernames
from .roles import resolve_active_role, switchable_roles


bp = Blueprint("sessions", __name__)


def _call(send, *args):
    """Return (data, status) from the sessions or payments service."""
    try:
        response = send(*args)
        return response.json(), response.status_code
    except (requests.RequestException, ValueError) as error:
        current_app.logger.warning("%s failed (%s)", send.__name__, type(error).__name__)
        return {"error": "This is unavailable right now. Try again soon."}, 502


def _path(*parts):
    return "/" + "/".join(quote(part, safe="") for part in parts)


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _chat_partners():
    """People the signed-in tutor has a chat with, as {id: username}."""
    response = messaging_post(requests, "/mychats/me", {"user": g.user})
    response.raise_for_status()
    chats = add_chat_usernames(response.json().get("chats", []))
    return {chat["otherUserId"]: chat["displayName"] for chat in chats}


def _tutor_modules():
    """Modules the signed-in user is an approved tutor for, as {id: name}."""
    with open_upstream(upstream_request("LMS_API_URL", "/students/me/modules")) as response:
        modules = clean_deep(json.load(response))["modules"]
    return {module["id"]: module["display_name"] for module in modules if "tutor" in module["roles"]}


def _offer_choices():
    """(students, modules) the tutor can choose from, or None if either list cannot be loaded."""
    try:
        return _chat_partners(), _tutor_modules()
    except HTTPError as error:
        error.close()
        current_app.logger.warning("Session offer choices failed with upstream HTTP status %s", error.code)
    except (requests.RequestException, HTTPException, URLError, OSError, ValueError, KeyError, TypeError) as error:
        current_app.logger.warning("Session offer choices failed (%s)", type(error).__name__)
    return None


@bp.get("/sessions")
@login_required
def sessions_page():
    """Offers and sessions. A simple page until session scheduling (YGPT-34) is built."""
    if not switchable_roles(g.user):
        return redirect("/dashboard")
    role = resolve_active_role(g.user)
    choices = _offer_choices() if role == "tutor" else None
    students, modules = choices or ({}, {})
    return render_template(
        "sessions.html",
        user=g.user,
        can_manage_college=can_manage_college(g.user),
        role=role,
        choices_failed=role == "tutor" and choices is None,
        students=students,
        modules=modules,
    )


@bp.get("/sessions/mine")
@login_required
def my_sessions():
    """The signed-in user's offers and sessions, with names and payments."""
    data, status = _call(sessions_request, "GET", _path("users", g.user["id"], "sessions"))
    if status != 200:
        return data, status
    proposals = data["proposals"]
    payments = {}
    if proposals:
        found, status = _call(payments_request, "/payments/lookup", {"sessionIds": [p["id"] for p in proposals]})
        if status != 200:
            return found, status
        payments = found["payments"]
    for proposal in proposals:
        proposal["role"] = "tutor" if proposal["tutorId"] == g.user["id"] else "student"
        proposal["otherUserId"] = proposal["studentId" if proposal["role"] == "tutor" else "tutorId"]
        proposal["payment"] = payments.get(proposal["id"])
    return {"sessions": add_chat_usernames(proposals)}


@bp.post("/proposals")
@login_required
def create_proposal():
    """Offer a session to a student the tutor has a chat with, for a module they tutor."""
    data = _json_body()
    choices = _offer_choices()
    if choices is None:
        return {"error": "Your students and modules could not be loaded. Try again soon."}, 502
    students, modules = choices
    student_id, module_id = data.get("studentId"), data.get("moduleId")
    if not isinstance(student_id, str) or student_id not in students:
        return {"error": "Choose a student you have a chat with."}, 400
    if not isinstance(module_id, str) or module_id not in modules:
        return {"error": "Choose a module you are a tutor for."}, 400
    return _call(sessions_request, "POST", "/proposals", {
        "tutorId": g.user["id"],
        "studentId": student_id,
        "moduleId": module_id,
        "moduleName": modules[module_id],
        "startTime": data.get("startTime"),
        "endTime": data.get("endTime"),
        "price": data.get("price"),
    })


@bp.post("/proposals/<proposal_id>/pay")
@login_required
def pay_for_proposal(proposal_id):
    """Agree to an offer. Returns the address of the page to pay on."""
    proposal, status = _call(sessions_request, "GET", _path("proposals", proposal_id))
    if status != 200:
        return proposal, status
    if proposal["studentId"] != g.user["id"]:
        abort(403, "You are not the student for this session")
    if proposal["status"] != "open":
        return {"error": "This offer is no longer open."}, 409
    return _call(payments_request, "/checkouts", {"proposal": proposal})


@bp.post("/proposals/<proposal_id>/close")
@login_required
def close_proposal(proposal_id):
    """Decline an offer as the student, or withdraw it as the tutor."""
    return _call(sessions_request, "POST", _path("proposals", proposal_id, "close"), {"userId": g.user["id"]})


@bp.post("/sessions/<session_id>/cancel")
@login_required
def cancel_session(session_id):
    return _call(sessions_request, "POST", _path("sessions", session_id, "cancel"), {"userId": g.user["id"]})


@bp.post("/sessions/<session_id>/refund")
@login_required
def answer_refund(session_id):
    """The tutor accepts or disputes the refund after a late cancellation."""
    accept = _json_body().get("accept")
    if not isinstance(accept, bool):
        return {"error": "accept must be true or false"}, 400
    return _call(payments_request, "/refund-reviews",
                 {"sessionId": session_id, "tutorId": g.user["id"], "accept": accept})
