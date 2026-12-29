from flask import Blueprint, request
import uuid
from flask import current_app
from models.Request import TutoringRequest

bp = Blueprint('student_request', __name__) 

@bp.route('/requests', methods=['POST'])
def create_request():
    """Create a new tutoring request.
    Required JSON fields: studentId, moduleId, collegeId, description,
    preferredTime, and location.

    Optional fields: budget, status (defaults to "Open"),
    acceptedProposalId, sessionId, createdAt, and updatedAt.

    Returns the created tutoring request as JSON.
    """
    request_data = request.get_json()
    request_proposal_service = current_app.config['request_proposal_service']
    tutoring_request = TutoringRequest(id=uuid.uuid4().hex, **request_data)
    return request_proposal_service.create_request(tutoring_request), 201


@bp.route('/requests/<request_id>', methods=['PUT'])
def update_request(request_id):
    request_data = request.get_json()
    request_proposal_service = current_app.config['request_proposal_service']
    return request_proposal_service.update_request(request_id, request_data), 200

@bp.route('/requests/<student_id>', methods=['GET'])
def get_requests(student_id):
    request_proposal_service = current_app.config['request_proposal_service']
    return request_proposal_service.get_requests(student_id), 200