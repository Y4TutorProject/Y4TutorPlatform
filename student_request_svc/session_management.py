from flask import Blueprint, current_app, g, jsonify, request
import uuid
from flask import current_app
from .models.Request import TutoringRequest
from .request_auth import dashboard_user
from .request_proposal_service import ProposalTransitionError
from .app_logger import get_logger

bp = Blueprint('session', __name__, url_prefix='/requests/sessions') 
logger = get_logger()

@bp.route('/request_session', methods=['POST'])
@dashboard_user
def request_session():
    """ Expected body of the request to contain type, request_id, proposal_id, student_id, tutor_id, and details for requesting a tutoring session. 
    Compulsory fields depend on the type:
      - For 'proposal', proposal_id is compulsory.
      - For 'direct', student_id, tutor_id, and details are compulsory.
    Type can be either 'direct' or 'proposal'.
      For 'proposal', proposal_id must be provided. For 'direct', a new tutoring request will be created.
    """
    try:
        request_proposal_service = current_app.config.get("request_proposal_service")
        data = request.get_json()
        student_id = data.get("student_id")
        tutor_id = data.get("tutor_id")
        session_type = data.get("type")
        request_id = data.get("request_id")
        proposal_id = data.get("proposal_id")
        details = data.get("details")

        session_data = {
            "student_id": student_id,
            "tutor_id": tutor_id,
            "type": session_type,
            "request_id": request_id,
            "proposal_id": proposal_id,
            "details": details
        }
        logger.info(f"Requesting session with data: {session_data}")
        session = request_proposal_service.request_session(**session_data)
        return jsonify(f"Session requested successfully : {session}"), 201
    except ProposalTransitionError as e:
        logger.warning(f"Session request refused: {e.message}")
        return jsonify({"error": e.message}), e.status_code
    except Exception:
        logger.exception("Error requesting session")
        return jsonify({"error": "Error requesting session"}), 500

@bp.route('/tutor_session_requests/', defaults={'status': None}, methods=['GET'])
@bp.route('/tutor_session_requests/<status>', methods=['GET'])
@dashboard_user
def get_tutor_session_requests(status):
    """ get all the proposals the user has sent"""
    try:
        request_proposal_service = current_app.config.get("request_proposal_service")
        tutor_id = g.user.get("id")
        proposals = request_proposal_service.get_my_proposals(tutor_id)
        if status:
            proposals = [p for p in proposals if p.get("status") == status]
        logger.info(f"Retrieved proposals for tutor {tutor_id}: {proposals}")
        # for each proposal, get the corresponding tutoring request details
        for proposal in proposals:
            request_id = proposal.get("requestId")
            if request_id:
                tutoring_request = request_proposal_service.get_request_by_id(request_id)
                proposal["tutoring_request"] = tutoring_request
        return jsonify(proposals), 200
    except Exception as e:
        logger.error(f"Error getting tutor session requests: {e}")
        return jsonify({"error": str(e)}), 500


@bp.route('/accept_session', methods=['POST'])
@dashboard_user
def accept_session():
    """ Endpoint for accepting a session request based on request_id and proposal_id """
    if "tutor" not in g.request_user["roles"]:
        return jsonify({"error": "Tutor role required"}), 403
    data = request.get_json(silent=True) or {}
    request_id = data.get("request_id")
    proposal_id = data.get("proposal_id")
    if not request_id or not proposal_id:
        return jsonify({"error": "request_id and proposal_id are required"}), 400
    try:
        request_proposal_service = current_app.config.get("request_proposal_service")
        request_proposal_service.session_accepted(request_id, proposal_id, g.request_user["user_id"])
        return jsonify({"message": "Session accepted successfully"}), 200
    except ProposalTransitionError as e:
        logger.warning(f"Session not accepted for request {request_id}: {e.message}")
        return jsonify({"error": e.message}), e.status_code
    except Exception:
        logger.exception(f"Error accepting session for request {request_id}")
        return jsonify({"error": "Error accepting session"}), 500