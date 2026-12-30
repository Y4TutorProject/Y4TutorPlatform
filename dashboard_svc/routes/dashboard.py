from flask import Blueprint, abort, g, jsonify, redirect, render_template, session
import logging
from urllib.parse import urlsplit

import requests

from ..users_client import login_required
from .roles import switchable_roles, resolve_active_role
from .account import _preference_onboarding, can_manage_college, is_platform_admin
from .admin import render_admin_dashboard
from .student import render_student_dashboard
from .tutor import needs_teaching_preferences, render_tutor_dashboard
from .lecturer import render_lecturer_dashboard

bp = Blueprint("dashboard", __name__)
logger = logging.getLogger(__name__)

SWITCHABLE = ("tutor", "student")


@bp.get('/admin-dashboard')
@login_required
def admin_dashboard():
    if not can_manage_college(g.user):
        abort(403)
    return render_admin_dashboard(g.user, True)



@bp.get("/dashboard")
@login_required
def dashboard():
    user = g.user
    active_role = resolve_active_role(user)
    if user.get("username_completed") is False:
        return redirect("/choose-username")

    if not user.get("roles"):
        return redirect("/account")
    if _preference_onboarding("learning", user):
        return redirect("/preferences")

    manages_college = can_manage_college(user)

    if active_role == "tutor":
        if needs_teaching_preferences(user):
            return redirect("/preferences?type=teaching")
        return render_tutor_dashboard(user, manages_college)
    if active_role == "student":
        return render_student_dashboard(user, manages_college)
    if manages_college:
        return render_admin_dashboard(user, manages_college)
    if is_platform_admin(user):
        return redirect("/platform-dashboard")
    return redirect("/account")

# role switching e.g. letting a user switch between tutor and student dashboards if they have both roles
@bp.post("/dashboard/switch/<role>")
@login_required
def switch_dashboard(role):
    if role not in switchable_roles(g.user):
        abort(403)
    session["active_role"] = role
    return redirect("/dashboard")


@bp.get('/tutor-applications')
@login_required
def lecturer_applications():
    return render_template('lecturer_applications.html', user=g.user,
                           can_manage_college=can_manage_college(g.user))

@bp.get('/notification-center')
@login_required
def notifications():
    from notification_handler import get_notifications
    recipient_id = g.user.get("id")
    notifications = get_notifications(recipient_id)
    for notification in notifications["items"]:
        link = notification.get("link")
        if (not isinstance(link, str) or not link or "\\" in link
                or any(ord(char) < 32 or ord(char) == 127 for char in link)):
            if link:
                logger.warning("Notification has an invalid link")
            notification["display_link"] = None
            continue
        try:
            parsed = urlsplit(link)
            valid = (
                (link.startswith("/") and not link.startswith("//") and not parsed.netloc)
                or (parsed.scheme in ("http", "https") and bool(parsed.netloc))
            )
        except ValueError:
            valid = False
        if not valid:
            logger.warning("Notification has an invalid link")
        notification["display_link"] = link if valid else None
    return render_template('notifications.html', user=g.user, notifications=notifications)


@bp.get("/notification-unread-count")
@login_required
def notification_unread_count():
    from notification_handler import get_unread_count
    try:
        count = get_unread_count(g.user["id"])
    except (requests.RequestException, ValueError, KeyError):
        logger.exception("Could not retrieve unread notification count")
        return jsonify(error="Notification count unavailable."), 503
    return jsonify(count=count)


@bp.post("/notification-center/read")
@login_required
def mark_notifications_read():
    from notification_handler import mark_notifications_read as mark_read
    try:
        marked = mark_read(g.user["id"])
    except (requests.RequestException, ValueError, KeyError):
        logger.exception("Could not mark notifications as read")
        return jsonify(error="Could not mark notifications as read."), 503
    return jsonify(marked=marked)


@bp.get('/lecturer-dashboard')
@login_required
def lecturer_dashboard():
    return render_lecturer_dashboard(g.user, can_manage_college(g.user))


