from flask import Blueprint, g, jsonify, request
import uuid
from flask import current_app
from .models.Request import TutoringRequest
from .request_auth import dashboard_user
from .app_logger import get_logger

bp = Blueprint('student_request', __name__) 

@bp.route('/requests', methods=['POST'])
@dashboard_user
def create_request():
    """Create a new tutoring request.
    Required JSON fields: studentId, moduleId, collegeId, description,
    preferredTime, and location.

    Optional fields: budget, status (defaults to "Open"),
    acceptedProposalId, sessionId, createdAt, and updatedAt.

    Returns the created tutoring request as JSON.
    """
    user = g.request_user
    if "student" not in user["roles"]:
        return jsonify(error="Student role required."), 403
    request_data = request.get_json(silent=True)
    if not isinstance(request_data, dict):
        return jsonify(error="JSON object required."), 400
    allowed = {"moduleId", "description", "preferredTime", "location", "budget"}
    if set(request_data) - (allowed | {"studentId", "collegeId"
    }):
        return jsonify(error="Unsupported request fields."), 400
    if (request_data.get("studentId", user["user_id"]) != user["user_id"]
            or request_data.get("collegeId", user["college_id"]) != user["college_id"]):
        return jsonify(error="Cannot create a request for another user or college."), 403
    if not all(name in request_data for name in ("moduleId", "description", "preferredTime", "location")):
        return jsonify(error="Missing request fields."), 400
    request_data["studentId"] = user["user_id"]
    request_data["collegeId"] = user["college_id"]
    request_proposal_service = current_app.config['request_proposal_service']
    tutoring_request = TutoringRequest(id=uuid.uuid4().hex, **request_data)
    return request_proposal_service.create_request(tutoring_request), 201


@bp.route('/requests/<request_id>', methods=['PUT'])
@dashboard_user
def update_request(request_id):
    user = g.request_user
    if "student" not in user["roles"]:
        return jsonify(error="Student role required."), 403
    request_data = request.get_json(silent=True)
    allowed = {"moduleId", "description", "preferredTime", "location", "budget"}
    if not isinstance(request_data, dict) or not request_data or set(request_data) - allowed:
        return jsonify(error="Invalid editable request fields."), 400
    request_proposal_service = current_app.config['request_proposal_service']
    result = request_proposal_service.update_owned_request(
        request_id, user["user_id"], user["college_id"], request_data
    )
    if result is None:
        return jsonify(error="Request not found or cannot be updated."), 404
    return result, 200

@bp.route("/requests/get_request/<request_id>", methods=['GET'])
@dashboard_user
def get_request(request_id):
    request_proposal_service = current_app.config['request_proposal_service']
    try:
        result = request_proposal_service.get_request_by_id(request_id)
        if not result:
            return jsonify(error="Request not found."), 404
        return jsonify(result), 200
    except Exception as e:
        get_logger().error(f"Error getting request: {e}")
        return jsonify(error=str(e)), 400

@bp.route('/requests/<student_id>', methods=['GET'])
@dashboard_user
def get_requests(student_id):
    request_proposal_service = current_app.config['request_proposal_service']
    user = g.request_user
    if student_id == user["user_id"] and "student" in user["roles"]:
        modules = None
    elif "tutor" in user["roles"]:
        modules = user["tutor_modules"]
    else:
        return jsonify(error="Not authorized."), 403
    return request_proposal_service.get_authorized_requests(
        student_id, user["college_id"], modules
    ), 200
    

@bp.route('/requests/module/<module_id>', methods=['GET'])
@dashboard_user
def get_requests_for_module(module_id):
    try:
        college_id = g.request_user["college_id"]
        request_proposal_service = current_app.config['request_proposal_service']
        # return only requests the tutor has not proposed for
        tutor_id = g.request_user["user_id"]
        all_requests = request_proposal_service.get_requests_by_module_id(college_id, module_id)
        filtered_requests = []
        for req in all_requests:
            proposals = request_proposal_service.get_proposals_by_request_id(req["id"])
            if not any(p["tutorId"] == tutor_id for p in proposals):
                filtered_requests.append(req)
        return jsonify(filtered_requests), 200
    except Exception as e:
        get_logger().error(f"Error getting requests for module: {e}")
        return jsonify(error=str(e)), 400

@bp.route('/requests/<request_id>', methods=['DELETE'])
@dashboard_user
def delete_request(request_id):
    user = g.request_user
    if "student" not in user["roles"]:
        return jsonify(error="Student role required."), 403
    request_proposal_service = current_app.config['request_proposal_service']
    try:
        request_proposal_service.delete_request(request_id, user["user_id"], user["college_id"])
        return '', 204
    except Exception as e:
        get_logger().error(f"Error deleting tutor request: {e}")
        return jsonify(error=str(e)), 400