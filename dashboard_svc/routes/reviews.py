"""Reviews after a completed session (YGPT-85). The browser calls these; they call reviews_svc
signed, with the signed-in person as the reviewer, so nobody can review as someone else."""
from flask import Blueprint, g, request

from ..sessions_client import reviews_request
from ..users_client import login_required
from .messaging import add_chat_usernames
from .sessions import _call, _json_body, _path

bp = Blueprint("reviews", __name__)


@bp.post("/reviews")
@login_required
def leave_review():
    """Review the other person in a completed session: 1 to 5 stars and an optional comment."""
    data = _json_body()
    return _call(reviews_request, "POST", "/reviews", {
        "sessionId": data.get("sessionId"),
        "reviewerId": g.user["id"],
        "rating": data.get("rating"),
        "comment": data.get("comment"),
        # Reports about the review, and automatic tickets, go to this college's admins.
        "collegeId": g.user.get("college_id") or None,
    })


@bp.post("/reviews/<review_id>/report")
@login_required
def report_review(review_id):
    """Report a review to admins as the signed-in person (YGPT-89)."""
    data = _json_body()
    return _call(reviews_request, "POST", _path("reviews", review_id, "report"), {
        "reporterId": g.user["id"],
        "reporterUsername": g.user.get("username"),
        "collegeId": g.user.get("college_id") or None,
        "reason": data.get("reason"),
        "details": data.get("details"),
    })


@bp.get("/reviews/pending")
@login_required
def sessions_to_review():
    """Completed sessions the signed-in person can still review, with the other person's name."""
    data, status = _call(reviews_request, "GET", _path("users", g.user["id"], "review-windows"))
    if status != 200:
        return data, status
    return {"windows": add_chat_usernames(data["windows"])}


@bp.get("/users/<user_id>/reviews")
@login_required
def reviews_about(user_id):
    """Reviews about someone as a tutor (the default) or as a student, with each reviewer's name."""
    role = request.args.get("as", "tutor")
    if role not in ("tutor", "student"):
        return {"error": "Choose tutor or student."}, 400
    data, status = _call(reviews_request, "GET", _path("users", user_id, "reviews") + "?as=" + role)
    if status != 200:
        return data, status
    named = add_chat_usernames([{"otherUserId": review["reviewerId"]} for review in data["reviews"]])
    for review, name in zip(data["reviews"], named):
        review["reviewerName"] = name["displayName"]
        # Anyone but its writer can report a review. Older reviews have no ID to report.
        review["canReport"] = bool(review.get("id")) and review["reviewerId"] != g.user["id"]
    return data
