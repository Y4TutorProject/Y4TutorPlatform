from flask import Blueprint, abort, g, redirect, render_template

from users_client import login_required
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
