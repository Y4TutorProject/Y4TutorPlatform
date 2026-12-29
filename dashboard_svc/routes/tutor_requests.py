""" handles requests to the request-proposal service"""

from urllib.error import HTTPError

from flask import Blueprint, request, current_app, render_template, g, url_for, redirect
import requests
from users_client import login_required
from .sessions import LMS_ERRORS, _student_modules
from notification_handler import send_create_request_notification

bp = Blueprint('tutor_requests', __name__)

@bp.route('/myrequests', methods=['GET'])
@login_required
def my_requests():
    user_requests = requests.get(
        current_app.config["STUDENT_REQUEST_API_URL"].rstrip("/") + f"/requests/{g.user.get('id')}",
        headers={"Authorization": request.headers.get("Authorization")},
        timeout=5   
    )
    tutoring_requests = user_requests.json()
    module_names = {}
    module_error = None
    if tutoring_requests:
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
def create_request(message=None):
    """sends request to student-request service to create a service and re-renders the requests page"""
    data = request.get_json()
    response = requests.post(
        current_app.config["STUDENT_REQUEST_API_URL"].rstrip("/") + "/requests",
        headers={"Authorization": request.headers.get("Authorization")},
        json=data,
        timeout=5
    )
    if response.status_code == 201:
        message = "Request created successfully."
        send_create_request_notification(data)
    else:
        message = "Failed to create request."
    return redirect(url_for('tutor_requests.my_requests', message=message))
