import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote

import requests
from flask import Blueprint, abort, current_app, g, request

from clean_text import clean_deep
from sessions_client import payments_request, sessions_request
from users_client import login_required, open_upstream, upstream_request
from .messaging import add_chat_usernames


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


def _lms(path):
    with open_upstream(upstream_request("LMS_API_URL", path)) as response:
        return json.load(response)


def _student_modules():
    """The signed-in student's modules, as {id: name}."""
    return {module["id"]: module["display_name"] for module in clean_deep(_lms("/students/me"))["modules"]}


def _is_tutor_for(tutor_id, module_id):
    return tutor_id in _lms(_path("students", "me", "modules", module_id, "tutors"))["tutor_ids"]


def _lms_unavailable(error):
    if isinstance(error, HTTPError):
        error.close()
    current_app.logger.warning("Session module lookup failed (%s)", type(error).__name__)
    return {"error": "Your modules could not be loaded. Try again soon."}, 502


LMS_ERRORS = (URLError, OSError, ValueError, KeyError, TypeError)  # HTTPError is a URLError


@bp.get("/sessions/mine")
@login_required
def my_sessions():
    """The signed-in user's requests and sessions, with names and payments."""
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


@bp.get("/sessions/tutors/<tutor_id>/modules")
@login_required
def modules_with_tutor(tutor_id):
    """The signed-in student's modules that this person tutors, for requesting a session from a chat."""
    try:
        return {"modules": [{"id": module_id, "name": name} for module_id, name in _student_modules().items()
                            if _is_tutor_for(tutor_id, module_id)]}
    except LMS_ERRORS as error:
        return _lms_unavailable(error)


@bp.post("/proposals")
@login_required
def request_session():
    """Ask a tutor for a session in one of the student's modules."""
    data = _json_body()
    tutor_id, module_id = data.get("tutorId"), data.get("moduleId")
    if not isinstance(tutor_id, str) or not isinstance(module_id, str):
        return {"error": "Choose a tutor and module."}, 400
    try:
        modules = _student_modules()
        if module_id not in modules or not _is_tutor_for(tutor_id, module_id):
            return {"error": "This person is not a tutor for that module."}, 400
    except LMS_ERRORS as error:
        return _lms_unavailable(error)
    return _call(sessions_request, "POST", "/proposals", {
        "tutorId": tutor_id,
        "studentId": g.user["id"],
        "moduleId": module_id,
        "moduleName": modules[module_id],
        "startTime": data.get("startTime"),
        "endTime": data.get("endTime"),
    })


@bp.post("/proposals/<proposal_id>/accept")
@login_required
def accept_request(proposal_id):
    """Accept a request as its tutor, at a price in cents."""
    return _call(sessions_request, "POST", _path("proposals", proposal_id, "accept"),
                 {"userId": g.user["id"], "price": _json_body().get("price")})


@bp.post("/proposals/<proposal_id>/pay")
@login_required
def pay_for_proposal(proposal_id):
    """Agree to the tutor's price. Returns the address of the page to pay on."""
    proposal, status = _call(sessions_request, "GET", _path("proposals", proposal_id))
    if status != 200:
        return proposal, status
    if proposal["studentId"] != g.user["id"]:
        abort(403, "You are not the student for this session")
    if proposal["status"] != "open":
        return {"error": "This session is not waiting to be paid for."}, 409
    return _call(payments_request, "/checkouts", {"proposal": proposal, "collegeId": g.user.get("college_id")})


@bp.post("/proposals/<proposal_id>/close")
@login_required
def close_proposal(proposal_id):
    """Turn down or take back a request or offer."""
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


@bp.post("/sessions/<session_id>/tip")
@login_required
def tip_tutor(session_id):
    """Tip the tutor after a completed session. Returns the address of the page to pay on."""
    session, status = _call(sessions_request, "GET", _path("sessions", session_id))
    if status != 200:
        return session, status
    if session["studentId"] != g.user["id"]:
        abort(403, "You are not the student for this session")
    if session["status"] != "completed":
        return {"error": "You can tip once the session is completed."}, 409
    return _call(payments_request, "/tips",
                 {"sessionId": session_id, "studentId": g.user["id"], "amount": _json_body().get("amount")})


# Test buttons. The services refuse these unless DEV_MODE is on.

@bp.post("/sessions/<session_id>/test-complete")
@login_required
def complete_early(session_id):
    return _call(sessions_request, "POST", _path("test", "sessions", session_id, "complete"), {"userId": g.user["id"]})


@bp.post("/sessions/<session_id>/test-skip-dispute")
@login_required
def skip_dispute_period(session_id):
    return _call(payments_request, "/test/skip-dispute-period", {"sessionId": session_id, "userId": g.user["id"]})
