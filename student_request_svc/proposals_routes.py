from flask import Blueprint, g, jsonify, request
import uuid
from flask import current_app
from pymongo.errors import DuplicateKeyError, PyMongoError
from models.Proposal import Proposal
from request_proposal_service import ProposalTransitionError
from request_auth import dashboard_user
from app_logger import get_logger

bp = Blueprint('proposals', __name__, url_prefix='/proposals')           

@bp.route('/create_proposal', methods=['POST'])
@dashboard_user
def send_proposal():
    """Send a proposal for a tutoring request."""
    request_service = current_app.config["request_proposal_service"]
    user = g.request_user
    # va;idate the user is a tutor
    current_app.logger.info("Creating proposal for tutor: %s", user.get("user_id"))
    if "tutor" not in user.get("roles"):
        current_app.logger.error("Attempt to send proposal by non-tutor user: %s", user["user_id"])
        return jsonify({"error": "User must be a tutor to send proposals"}), 403
    data = request.get_json()
    requestId = data.get("requestId")
    if not requestId:
        current_app.logger.error("Missing requestId in proposal creation request")
        return jsonify({"error": "requestId is required"}), 400
    # check that the request exists and has not been accepted or closed
    tutoring_request = request_service.get_request_by_id(requestId)
    if not tutoring_request:
        current_app.logger.error("Request not found for requestId: %s", requestId)
        return jsonify({"error": "Request not found"}), 404
    if tutoring_request["status"] in ["Accepted", "Cancelled"]:
        current_app.logger.error("Cannot send proposal for requestId: %s with status: %s", requestId, tutoring_request["status"])
        return jsonify({"error": "Cannot send proposal for this request"}), 400


    try:
        proposal = request_service.send_proposal(requestId, tutor_id=user["user_id"])
    except ProposalTransitionError as e:
        return jsonify(error=e.message), e.status_code
    except DuplicateKeyError:
        return jsonify(error="Proposal already sent for this request."), 409
    except PyMongoError:
        current_app.logger.exception("Proposal creation failed")
        return jsonify(error="Proposal service unavailable. Please retry."), 503

    return jsonify(proposal), 201


def transition_response(transition, *args):
    """Handle the transition of a proposal and return an appropriate response."""
    try:
        return jsonify(transition(*args)), 200
    except ProposalTransitionError as e:
        return jsonify(error=e.message), e.status_code
    except PyMongoError:
        current_app.logger.exception("Proposal transition failed")
        return jsonify(error="Proposal update unavailable. Please retry."), 503


@bp.route('/<proposal_id>/select', methods=['POST'])
@dashboard_user
def select_proposal(proposal_id):
    """Select a tutor's proposal for the logged-in student's request."""
    user = g.request_user
    if "student" not in user["roles"]:
        return jsonify(error="Student role required."), 403
    return transition_response(
        current_app.config["request_proposal_service"].select_proposal,
        proposal_id, user["user_id"], user["college_id"],
    )


@bp.route('/<proposal_id>/decline', methods=['POST'])
@dashboard_user
def decline_proposal(proposal_id):
    """Decline the selection of the logged-in tutor's proposal."""
    user = g.request_user
    if "tutor" not in user["roles"]:
        return jsonify(error="Tutor role required."), 403
    return transition_response(
        current_app.config["request_proposal_service"].decline_proposal,
        proposal_id, user["user_id"], user["college_id"],
    )
    

@bp.route('/withdraw_proposal', methods=['POST'])
@dashboard_user
def withdraw_proposal():
    """Withdraw a proposal for the logged-in tutor."""
    request_service = current_app.config["request_proposal_service"]
    user = g.request_user
    if "tutor" not in user.get("roles"):
        current_app.logger.error("Attempt to withdraw proposal by non-tutor user: %s", user["user_id"])
        return jsonify({"error": "User must be a tutor to withdraw proposals"}), 403
    data = request.get_json()
    proposal_id = data.get("proposalId")
    if not proposal_id:
        current_app.logger.error("Missing proposalId in withdraw proposal request")
        return jsonify({"error": "proposalId is required"}), 400
    proposal = request_service.get_proposal_by_id(proposal_id)
    if not proposal or proposal["tutorId"] != user["user_id"]:
        current_app.logger.error("Proposal not found or not owned by tutor: %s", proposal_id)
        return jsonify({"error": "Proposal not found"}), 404
    if proposal["status"] in ["Accepted", "Rejected"]:
        current_app.logger.error("Cannot withdraw proposal with status: %s", proposal["status"])
        return jsonify({"error": "Cannot withdraw this proposal"}), 400
    try:
        request_service.withdraw_proposal(proposal_id, user["user_id"]) 
        current_app.logger.info("Proposal withdrawn successfully: %s", proposal_id)
        return jsonify({"message": "Proposal withdrawn successfully"}), 200
    except ProposalTransitionError as e:
        return jsonify(error=e.message), e.status_code
    except Exception as e:
        current_app.logger.error("Error withdrawing proposal: %s", e)
        return jsonify({"error": "Error withdrawing proposal"}), 500


@bp.route('/me', methods=['GET'])
@dashboard_user
def my_proposals():
    """Get all proposals for the logged-in tutor."""
    request_service = current_app.config["request_proposal_service"]
    user = g.request_user
    if "tutor" not in user.get("roles"):
        current_app.logger.error("Attempt to get proposals by non-tutor user: %s", user["user_id"])
        return jsonify({"error": "User must be a tutor to view proposals"}), 403
    try:
        proposals = request_service.get_my_proposals(user["user_id"])
        return jsonify(proposals), 200
    except Exception as e:
        current_app.logger.error("Error getting proposals for tutor: %s", e)
        return jsonify({"error": "Error getting proposals"}), 500

@bp.route('/<request_id>', methods=['GET'])
@dashboard_user
def get_proposals_by_request(request_id):
    """Get all proposals for a specific tutoring request."""
    request_proposal_service = current_app.config["request_proposal_service"]
    try:
        user = g.request_user
        tutoring_request = request_proposal_service.get_request_by_id(request_id)
        if ("student" not in user["roles"] or not tutoring_request
                or tutoring_request.get("studentId") != user["user_id"]
                or tutoring_request.get("collegeId") != user["college_id"]):
            return jsonify(error="Request not found."), 404
        proposals = request_proposal_service.get_proposals_by_request_id(request_id)
        return jsonify(proposals), 200
    except Exception as e:
        current_app.logger.error("Error getting proposals for request: %s", e)
        return jsonify({"error": "Error getting proposals"}), 500