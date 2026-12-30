""" handles requests to the request-proposal service"""

from urllib.error import HTTPError
from urllib.parse import quote

from flask import Blueprint, request, current_app, render_template, g, url_for, redirect, abort, flash, jsonify
import requests
from ..users_client import login_required
from .sessions import LMS_ERRORS, _student_modules, module_tutor_ids
from ..notification_handler import send_create_request_notification, send_proposal_created_notification
from ..student_requests_client import student_requests_request



# requests here should be prefixed with /requests
bp = Blueprint('tutor_requests', __name__, url_prefix='/requests')


@bp.get("/student-requests/<student_id>")
@login_required
def tutor_student_requests(student_id):
    module_id = request.args.get("module_id", "")
    if "tutor" not in g.user.get("roles", []):
        abort(403)
    if not module_id:
        abort(400)
    try:
        if g.user["id"] not in module_tutor_ids(module_id):
            abort(403)
        response = student_requests_request(
            "GET", f"/requests/{quote(student_id, safe='')}", tutor_modules=[module_id]
        )
        response.raise_for_status()
        return response.json()
    except LMS_ERRORS as error:
        if isinstance(error, HTTPError):
            error.close()
        current_app.logger.warning("Tutor request lookup failed (%s)", type(error).__name__)
        abort(503)
    except requests.RequestException as error:
        current_app.logger.warning("Student request service failed (%s)", type(error).__name__)
        abort(503)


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
    try:
        user_requests = student_requests_request(
            "GET", f"/requests/{quote(g.user['id'], safe='')}"
        )
        user_requests.raise_for_status()
        tutoring_requests = user_requests.json()
    except (requests.RequestException, ValueError) as error:
        current_app.logger.warning("Student request lookup failed (%s)", type(error).__name__)
        abort(503)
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


@bp.get("/<request_id>/proposals")
@login_required
def request_proposals(request_id):
    if "student" not in g.user.get("roles", []):
        abort(403)
    try:
        response = student_requests_request("GET", f"/proposals/{quote(request_id, safe='')}")
        if response.status_code == 404:
            abort(404)
        response.raise_for_status()
        proposals = response.json()
        if not isinstance(proposals, list):
            raise ValueError("Invalid proposal list")
        return proposals
    except (requests.RequestException, ValueError) as error:
        current_app.logger.warning("Request proposal lookup failed (%s)", type(error).__name__)
        abort(503)

@bp.route("/create_request", methods=['POST'])
@login_required
def create_request():
    """sends request to student-request service to create a service and re-renders the requests page"""
    data = _form_fields()
    data["studentId"] = g.user["id"]
    data["collegeId"] = g.user.get("college_id")
    try:
        response = student_requests_request("POST", "/requests", data)
        current_app.logger.info("Request created successfully with ID %s", response.json().get("id"))
    except (requests.RequestException, ValueError):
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
    try:
        owned_response = student_requests_request("GET", f"/requests/{quote(g.user['id'], safe='')}")
        owned_response.raise_for_status()
        owned = owned_response.json()
        # Students may only edit their own requests.
        if request_id not in [item["id"] for item in owned]:
            abort(404)
        response = student_requests_request(
            "PUT", f"/requests/{quote(request_id, safe='')}", data
        )
    except (requests.RequestException, ValueError):
        response = None
    if response is not None and response.status_code == 200:
        flash("Request updated successfully.", "success")
    else:
        flash("Failed to update request.", "danger")
    return redirect(url_for('tutor_requests.my_requests'))

@bp.route("/delete_request", methods=['DELETE'])
@login_required
def delete_request():
    try:
        request_id = request.args.get("request_id", "")
        owned_response = student_requests_request("GET", f"/requests/{quote(g.user['id'], safe='')}")
        owned_response.raise_for_status()
        owned = owned_response.json()
        # Students may only delete their own requests.
        if request_id not in [item["id"] for item in owned]:
            current_app.logger.warning("Attempted to delete unauthorized request: %s", request_id)
            abort(404)
        response = student_requests_request(
            "DELETE", f"/requests/{quote(request_id, safe='')}"
        )
        flash("Request deleted successfully.", "success")
    except (requests.RequestException, ValueError):
        response = None
        current_app.logger.warning("Failed to delete request: %s - %s : %s", request_id, response.status_code if response else "No response", response.text if response else "No response")
        flash("Failed to delete request. Try again later!", "danger")
    return redirect(url_for('tutor_requests.my_requests'))

                                                             
@bp.route("/requests/module/<module_id>")
@login_required
def get_requests_for_module(module_id):
    try:
        response = student_requests_request("GET", f"/requests/module/{quote(module_id, safe='')}")
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        current_app.logger.warning("Failed to get requests for module: %s", module_id)
        return []



@bp.route("/requests/<request_id>/propose", methods=['POST'])
@login_required
def create_proposal(request_id):
    try:
        response = student_requests_request(
            "POST", f"/proposals/create_proposal", {"requestId": request_id}
        )
        if response.status_code == 404:
            flash("Request not found.", "warning")
        elif response.status_code == 200:
            flash("Request is not available.", "warning")
        elif response.status_code == 403:
            flash("Invalid permission.", "danger")
        elif response.status_code == 201:
            # get the requester's id and send a notification
            request_response = student_requests_request("GET", f"/requests/get_request/{quote(request_id, safe='')}")
            request_response.raise_for_status()
            request_data = request_response.json()
            current_app.logger.info("Retrieved request data: %s", request_data)
            recipient_id = request_data.get("studentId")
            send_proposal_created_notification(request_id, g.user["id"], g.user.get("username"), recipient_id)
            flash("Proposal created successfully.", "success")
        else:
            response.raise_for_status()
            current_app.logger.warning("Failed to create proposal for request: %s - %s : %s", request_id, response.status_code if response else "No response", response.text if response else "No response")
            flash("Failed to create proposal.", "danger")
    except (requests.RequestException, ValueError) as e:
        current_app.logger.warning("Failed to create proposal for request: %s. %s", request_id, str(e))
        flash("Failed to create proposal.", "danger")
    return redirect(url_for('dashboard.dashboard'))


@bp.route("/requests/proposals/me")
@login_required
def get_my_proposals():
    try:
        response = student_requests_request("GET", f"/proposals/me")
        response.raise_for_status()
        data =  response.json()
        # for each proposal, use the request ID to fetch additional request details
        for proposal in data:
            request_id = proposal.get("requestId")
            if request_id:
                try:
                    request_response = student_requests_request("GET", f"/requests/get_request/{quote(request_id, safe='')}")
                    request_response.raise_for_status()
                    proposal["requestDetails"] = request_response.json()
                except (requests.RequestException, ValueError):
                    current_app.logger.warning("Failed to get request details for request: %s", request_id)
        return data
    except (requests.RequestException, ValueError):
        current_app.logger.warning("Failed to get proposals for user: %s", g.user["id"])
        return []


@bp.route("/requests/proposals/withdraw/<proposal_id>", methods=["POST"])
@login_required
def withdraw_proposal(proposal_id):
    try:
        response = student_requests_request("POST", "/proposals/withdraw_proposal", {"proposalId": proposal_id})
        if response.status_code == 200:
            flash("Proposal withdrawn successfully.", "success")
        else:
            response.raise_for_status()
            flash("Failed to withdraw proposal.", "danger")
    except (requests.RequestException, ValueError) as e:
        current_app.logger.warning("Failed to withdraw proposal: %s. %s", proposal_id, str(e))
        flash("Failed to withdraw proposal.", "danger")
    return redirect(url_for('dashboard.dashboard'))

@bp.route("/request_session", methods=["POST"])
@login_required
def request_session():
    """ student requests a tutoring session, either directly or via a proposal. Expects form data with type, request_id, proposal_id, and details. Returns a redirect to the dashboard with a flash message indicating success or failure. """
    try:
        session_type = request.form.get("type")
        tutor_id = request.form.get("tutorId")
        startTime = request.form.get("startTime")
        endTime = request.form.get("endTime")
        request_id = request.form.get("request_id")
        proposal_id = request.form.get("proposal_id")
        details = {
            "startTime": startTime,
            "endTime": endTime
        }
        body = {
            "studentId": g.user.get("id"),
            "type": session_type,
            "tutorId": tutor_id,
            "request_id": request_id,
            "proposal_id": proposal_id,
            "details": details
        }
        current_app.logger.info("Requesting session with details: %s", body)

        response = student_requests_request("POST", "/requests/sessions/request_session", body)
        if response.status_code == 201:
            current_app.logger.info("Session requested successfully for tutor: %s", tutor_id)
            flash("Session requested successfully. The tutor will be notified.", "success")
        else:
            current_app.logger.warning("Failed to request session for tutor: %s", tutor_id)
            response.raise_for_status()
            flash("Failed to request session.", "danger")
    except (requests.RequestException, ValueError) as e:
        current_app.logger.warning("Failed to request session: %s. %s", request_id, str(e))
        flash("Failed to request session.", "danger")
    return redirect(url_for('tutor_requests.my_requests'))

@bp.route("/session_requests/", defaults={'status': None}, methods=["GET"])
@bp.route("/session_requests/<status>", methods=["GET"])
@login_required
def session_requests(status):
    try:
        url = "/requests/sessions/tutor_session_requests/"
        if status:
            url += status
        response = student_requests_request("GET", url)
        if response.status_code == 200:
            session_requests = response.json()
            return jsonify(session_requests), 200
        else:
            response.raise_for_status()
            return jsonify({"error": "Failed to fetch session requests."}), 500
    except (requests.RequestException, ValueError) as e:
        current_app.logger.warning("Failed to fetch session requests: %s", str(e))
        return jsonify({"error": "Failed to fetch session requests."}), 500

@bp.route("/accept_session", methods=["POST"])
@login_required
def accept_session():
    try:
        if "tutor" not in g.user.get("roles", []):
            flash("Only tutors can accept sessions.", "danger")
            return redirect(url_for('tutor_requests.dashboard'))
        request_id = request.form.get("request_id")
        proposal_id = request.form.get("proposal_id")
        body = {
            "request_id": request_id,
            "proposal_id": proposal_id
        }
        response = student_requests_request("POST", "/requests/sessions/accept_session", body)
        if response.status_code == 200:
            flash("Session accepted successfully.", "success")
        else:
            try:
                reason = response.json().get("error", "")
            except (ValueError, AttributeError):
                reason = ""
            current_app.logger.warning("Failed to accept session (%s): %s", response.status_code, reason)
            flash(f"Failed to accept session. {reason}".strip(), "danger")
    except (requests.RequestException, ValueError) as e:
        current_app.logger.warning("Failed to accept session: %s", str(e))
        flash("Failed to accept session.", "danger")
    return redirect(url_for('dashboard.dashboard'))
