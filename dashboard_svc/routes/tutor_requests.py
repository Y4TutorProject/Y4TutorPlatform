""" handles requests to the request-proposal service"""

from urllib.error import HTTPError

from flask import Blueprint, request, current_app, render_template, g, url_for, redirect, abort, flash
import requests
from users_client import login_required
from .sessions import LMS_ERRORS, _student_modules
from notification_handler import send_create_request_notification

bp = Blueprint('tutor_requests', __name__)


def _request_service_url(path):
    return current_app.config["STUDENT_REQUEST_API_URL"].rstrip("/") + path


def _form_fields():
    """The editable request fields from the popup form."""
    fields = {
        name: request.form.get(name, "").strip()
        for name in ("moduleId", "description", "preferredTime", "location")
    }
    if not all(fields.values()):
        abort(400)
    try:
        budget = request.form.get("budget", "").strip()
        fields["budget"] = float(budget) if budget else None
    except ValueError:
        abort(400)
    return fields


@bp.route('/myrequests', methods=['GET'])
@login_required
def my_requests():
    user_requests = requests.get(
        _request_service_url(f"/requests/{g.user.get('id')}"),
        headers={"Authorization": request.headers.get("Authorization")},
        timeout=5   
    )
    tutoring_requests = user_requests.json()
    module_names = {}
    module_error = None
    try:
        module_names = _student_modules()
    except LMS_ERRORS as error:
        if isinstance(error, HTTPError):
            error.close()
        current_app.logger.warning("Request module lookup failed (%s)", type(error).__name__)
        module_error = "Module names could not be loaded. Please try again later."
    return render_template(
        "request-proposal/myrequests.html",
        requests=tutoring_requests,
        module_names=module_names,
        module_error=module_error,
    )

@bp.route("/create_request", methods=['POST'])
@login_required
def create_request():
    """sends request to student-request service to create a service and re-renders the requests page"""
    data = _form_fields()
    data["studentId"] = g.user["id"]
    data["collegeId"] = g.user.get("college_id")
    try:
        response = requests.post(
            _request_service_url("/requests"),
            headers={"Authorization": request.headers.get("Authorization")},
            json=data,
            timeout=5
        )
        current_app.logger.info("Request created successfully with ID %s", response.json().get("id"))
    except requests.RequestException:
        response = None
    if response is None or response.status_code != 201:
        flash("Failed to create request.", "danger")
        current_app.logger.error("Failed to create request. Response: %s", response.text if response else "No response")
        return redirect(url_for('tutor_requests.my_requests'))

    flash("Request created successfully.", "success")
    # The request is already saved, so a notification failure must not fail the page.
    try:
        send_create_request_notification(
            request_id=response.json()["id"],
            module_id=data["moduleId"],
            actor_id=g.user["id"],
            student_name=g.user.get("username"),
        )
    except LMS_ERRORS as error:
        if isinstance(error, HTTPError):
            error.close()
        current_app.logger.warning("Request notification failed (%s): %s", type(error).__name__, error)
    return redirect(url_for('tutor_requests.my_requests'))

@bp.route("/update_request", methods=['POST'])
@login_required
def update_request():
    request_id = request.form.get("id", "")
    data = _form_fields()
    headers = {"Authorization": request.headers.get("Authorization")}
    try:
        owned = requests.get(
            _request_service_url(f"/requests/{g.user['id']}"), headers=headers, timeout=5
        ).json()
        # Students may only edit their own requests.
        if request_id not in [item["id"] for item in owned]:
            abort(404)
        response = requests.put(
            _request_service_url(f"/requests/{request_id}"),
            headers=headers,
            json=data,
            timeout=5
        )
    except (requests.RequestException, ValueError):
        response = None
    if response is not None and response.status_code == 200:
        flash("Request updated successfully.", "success")
    else:
        flash("Failed to update request.", "danger")
    return redirect(url_for('tutor_requests.my_requests'))