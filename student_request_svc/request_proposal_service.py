"""Request proposal service

TEMP notes for service
- Only one proposal can be accepted, updated in a single transaction.
- Accepting marks the other pending proposals Rejected.
- Cancelled or accepted requests take no new proposals.
- Only the owner can edit, cancel or decide on a request.
- Rejected proposals are kept, not deleted.
"""

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from models.ProposalStatus import ProposalStatus
from models.Request import TutoringRequest
from models.Proposal import Proposal
from models.timestamps import utc_now
from app_logger import get_logger

logger = get_logger(__name__)

# preferredTime comes from a datetime-local input, so it has no timezone.
LOCAL_TIMEZONE = ZoneInfo("Europe/Dublin")
SESSION_LENGTH = timedelta(minutes=60)
DEFAULT_PRICE_CENTS = 2000

class ProposalTransitionError(Exception):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class RequestProposalService:
    def __init__(self, requests_dao, proposals_dao):
        self.requests_dao = requests_dao
        self.proposals_dao = proposals_dao
        self.logger = get_logger(__name__)
        self.config = None 

    def create_request(self, request: TutoringRequest):
        try:
            self.requests_dao.create_request(request)
            return request.to_dict()
        except Exception as e:
            self.logger.error(f"Error creating tutor request: {e}")
            raise e
    

    def get_requests(self, student_id):
        tutor_requests =  self.requests_dao.get_requests_by_student_id(student_id)
        # get the proposal count for each request
        for request in tutor_requests:
            request_id = request["id"]
            proposals = self.proposals_dao.get_proposals_by_request_id(request_id)
            request["proposalCount"] = len(proposals)
        return tutor_requests

    def get_request_by_id(self, request_id):
        return self.requests_dao.get_request_by_id(request_id)
    

    def get_authorized_requests(self, student_id, college_id, modules):
        tutor_requests = self.requests_dao.get_authorized_requests(
            student_id, college_id, modules
        )
        for item in tutor_requests:
            item["proposalCount"] = len(
                self.proposals_dao.get_proposals_by_request_id(item["id"])
            )
        return tutor_requests

    def get_requests_by_module_id(self, college_id, module_id):
        return self.requests_dao.get_requests_by_module_id(college_id, module_id)

    def update_owned_request(self, request_id, student_id, college_id, update_fields):
        return self.requests_dao.update_owned_request(
            request_id, student_id, college_id, update_fields
        )

    def send_proposal(self, request_id, tutor_id):
        try:
            proposal = Proposal(id=str(uuid.uuid4()), tutorId=tutor_id, requestId=request_id) 

            def create(session):
                # Writing the request makes this conflict with a concurrent selection.
                if not self.requests_dao.transition_request(
                    {"id": request_id, "status": {"$nin": ["Accepted", "Cancelled"]}},
                    {"updatedAt": utc_now()},
                    session,
                ):
                    raise ProposalTransitionError("Cannot send proposal for this request", 400)
                self.proposals_dao.create_proposal(proposal, session=session)

            self.requests_dao.run_transaction(create)
            return proposal.to_dict()
        except Exception as e:
            self.logger.error(f"Error sending proposal: {e}")
            raise e

    def get_proposals_by_request_id(self, request_id):
        try:
            return self.proposals_dao.get_proposals_by_request_id(request_id)
        except Exception as e:
            self.logger.error(f"Error getting proposals for request: {e}")
            raise e

    def get_proposal_by_id(self, proposal_id):
        try:
            return self.proposals_dao.get_proposal_by_id(proposal_id)
        except Exception as e:
            self.logger.error(f"Error getting proposal: {e}")
            raise e

    def withdraw_proposal(self, proposal_id, tutor_id):
        try:
            proposal = self.proposals_dao.get_proposal_by_id(proposal_id)
            if not proposal or proposal["tutorId"] != tutor_id:
                raise Exception("Proposal not found or not owned by tutor")
            if proposal["status"] in [ProposalStatus.ACCEPTED.value, ProposalStatus.REJECTED.value, ProposalStatus.WITHDRAWN.value]:
                raise Exception("Cannot withdraw this proposal")
            if not self.proposals_dao.withdraw_proposal(proposal_id, tutor_id):
                raise ProposalTransitionError("Cannot withdraw this proposal", 400)
            return self.proposals_dao.get_proposal_by_id(proposal_id)
        except Exception as e:
            self.logger.error(f"Error withdrawing proposal: {e}")
            raise e

    def request_session(self,student_id=None, tutor_id=None, type = "direct", request_id=None, proposal_id=None, details=None):
        """ after a proposal is accepted, request a tutoring session for it. A student can also request a session directly without the request-proposal-flow. 
        Needs the request ID, student ID, and college ID to identify the tutoring request and ensure the student has permission to request a session.
        type is either direct or proposal.
        If type is "proposal", proposal_id must be provided.

        if  its direct we need to create a new tutoring request for it, default description will be used ("Direct tutoring request").
        if its from a proposal, we'll need to use the request id to get the session info like module id and all from the request service else we'll take the one supplied by the user in 'details'
          """
        try:
            if type == "proposal":
                if not proposal_id:
                    raise Exception("Proposal ID must be provided for proposal type")
                self.requests_dao.update_request(request_id, {"status": ProposalStatus.PENDING_CONFIRMATION.value})
                self.proposals_dao.update_proposal(proposal_id, {"status": ProposalStatus.PENDING_CONFIRMATION.value})
                logger.info(f"Requesting session for proposal {proposal_id}")
                return self.requests_dao.get_request_by_id(request_id)

            # TODO: direct requests need to create a new tutoring request and proposal
            if type == "direct":
                raise ProposalTransitionError("Direct session requests are not supported yet", 501)
            raise ProposalTransitionError("type must be 'direct' or 'proposal'", 400)
        except Exception as e:
            logger.error(f"Error requesting session: {e}")
            raise e


    def session_accepted(self, request_id, proposal_id, tutor_id):
        """
        after a student sends a session request, tutor accepts it: create the session in the session service, then mark the request and proposal as Accepted. only a request that is in "Pending Confirmation" status can be accepted.

        Nothing is updated unless the session is created, so a failed accept can be retried.
        """
        request = self.requests_dao.get_request_by_id(request_id)
        proposal = self.proposals_dao.get_proposal_by_id(proposal_id)
        if (not request or not proposal or proposal.get("requestId") != request_id
                or proposal.get("tutorId") != tutor_id):
            raise ProposalTransitionError("Request or proposal not found", 404)
        pending = ProposalStatus.PENDING_CONFIRMATION.value
        if request.get("status") != pending or proposal.get("status") != pending:
            raise ProposalTransitionError("This session is not waiting for confirmation", 409)

        self._create_session(request, proposal)

        accepted = ProposalStatus.ACCEPTED.value
        # The session service uses the proposal ID as the session ID, as payments does.
        self.requests_dao.update_request(request_id, {
            "status": accepted, "acceptedProposalId": proposal_id, "sessionId": proposal_id,
        })
        self.proposals_dao.update_proposal(proposal_id, {"status": accepted})
        self.logger.info(f"Session accepted for request {request_id} and proposal {proposal_id}")

    def _create_session(self, request, proposal):
        url = (self.config or {}).get("SESSION_API_URL")
        secret = (self.config or {}).get("STUDENT_REQUESTS_SHARED_SECRET")
        if not url or not secret:
            self.logger.error("SESSION_API_URL or STUDENT_REQUESTS_SHARED_SECRET is not set")
            raise ProposalTransitionError("Session booking is not configured", 503)

        try:
            start = datetime.fromisoformat(request.get("preferredTime"))
            if start.tzinfo is None:
                start = start.replace(tzinfo=LOCAL_TIMEZONE)
            budget = request.get("budget")
            price = DEFAULT_PRICE_CENTS if budget in (None, "") else round(float(budget) * 100)
        except (TypeError, ValueError, OverflowError):
            raise ProposalTransitionError("The request has an invalid preferred time or budget", 400)

        # The signature covers the exact bytes sent.
        body = json.dumps({
            "id": proposal["id"],
            "request_id": request["id"],
            "tutorId": proposal["tutorId"],
            "studentId": request.get("studentId"),
            "moduleId": request.get("moduleId"),
            "startTime": start.isoformat(),
            "endTime": (start + SESSION_LENGTH).isoformat(),
            "price": price,
        }).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-Student-Requests-Signature": hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest(),
        }
        try:
            response = requests.post(f"{url}/internal/sessions", data=body, headers=headers, timeout=10)
        except requests.RequestException:
            self.logger.exception(f"Could not reach the session service for request {request['id']}")
            raise ProposalTransitionError("The session service is unavailable. Please try again.", 502)

        if response.status_code not in (200, 201):
            self.logger.error(
                f"Session service rejected request {request['id']}: {response.status_code} {response.text}"
            )
            reason = "Please try again."
            if response.status_code == 400:
                try:
                    reason = response.json()["error"]
                except (ValueError, KeyError, TypeError):
                    pass
            raise ProposalTransitionError(f"The session could not be created. {reason}", 502)

    def get_my_proposals(self, tutor_id):
        try:
            return self.proposals_dao.get_proposals_by_tutor_id(tutor_id)
        except Exception as e:
            self.logger.error(f"Error getting proposals for tutor: {e}")
            raise e


    def select_proposal(self, proposal_id, student_id, college_id):
        def select(session):
            proposal = self.proposals_dao.find_proposal(proposal_id, session)
            tutoring_request = proposal and self.requests_dao.find_request(
                proposal["requestId"], session
            )
            if (not tutoring_request
                    or tutoring_request.get("studentId") != student_id
                    or tutoring_request.get("collegeId") != college_id):
                raise ProposalTransitionError("Proposal not found.", 404)
            request_id = tutoring_request["id"]
            result = {
                "requestId": request_id, "requestStatus": "Accepted",
                "acceptedProposalId": proposal_id,
                "proposalId": proposal_id, "proposalStatus": "Accepted",
            }
            if (tutoring_request.get("status") == "Accepted"
                    and tutoring_request.get("acceptedProposalId") == proposal_id
                    and proposal["status"] == "Accepted"):
                return result
            if (tutoring_request.get("status") != "Open"
                    or proposal["status"] != "Pending"
                    or not self.requests_dao.transition_request(
                        {"id": request_id, "studentId": student_id,
                         "collegeId": college_id, "status": "Open"},
                        {"status": "Accepted", "acceptedProposalId": proposal_id},
                        session,
                    )):
                raise ProposalTransitionError("Proposal can no longer be selected.", 409)
            self.proposals_dao.transition_proposals(
                {"id": proposal_id, "status": "Pending"},
                {"$set": {"status": "Accepted"}},
                session,
            )
            self.proposals_dao.transition_proposals(
                {"requestId": request_id, "id": {"$ne": proposal_id}, "status": "Pending"},
                {"$set": {"status": "Rejected", "rejectedBySelectionId": proposal_id}},
                session,
            )
            return result

        return self.requests_dao.run_transaction(select)

    def decline_proposal(self, proposal_id, tutor_id, college_id):
        def decline(session):
            proposal = self.proposals_dao.find_proposal(proposal_id, session)
            if not proposal or proposal.get("tutorId") != tutor_id:
                raise ProposalTransitionError("Proposal not found.", 404)
            request_id = proposal["requestId"]
            tutoring_request = self.requests_dao.find_request(request_id, session)
            if not tutoring_request or tutoring_request.get("collegeId") != college_id:
                raise ProposalTransitionError("Proposal not found.", 404)
            result = {
                "requestId": request_id,
                "proposalId": proposal_id, "proposalStatus": "Rejected",
            }
            # A declined selection is marked with its own id, which makes retries safe.
            if (proposal["status"] == "Rejected"
                    and proposal.get("rejectedBySelectionId") == proposal_id):
                return result
            if (proposal["status"] != "Accepted"
                    or not self.requests_dao.transition_request(
                        {"id": request_id, "collegeId": college_id,
                         "status": "Accepted", "acceptedProposalId": proposal_id},
                        {"status": "Open", "acceptedProposalId": None},
                        session,
                    )):
                raise ProposalTransitionError("Proposal is not the current selection.", 409)
            self.proposals_dao.transition_proposals(
                {"requestId": request_id, "status": "Rejected",
                 "rejectedBySelectionId": proposal_id},
                {"$set": {"status": "Pending"}, "$unset": {"rejectedBySelectionId": ""}},
                session,
            )
            self.proposals_dao.transition_proposals(
                {"id": proposal_id, "status": "Accepted"},
                {"$set": {"status": "Rejected", "rejectedBySelectionId": proposal_id}},
                session,
            )
            return result

        return self.requests_dao.run_transaction(decline)


    def reject_proposal(self, proposal_id):
        try:
            self.proposals_dao.update_proposal(proposal_id, {"status": "Rejected"})
            return self.proposals_dao.get_proposal_by_id(proposal_id)
        except Exception as e:
            self.logger.error(f"Error rejecting proposal: {e}")
            raise e

    def update_request(self, request_id, update_fields):
        # only a request that has not been accepted or cancelled can be updated
        request = self.requests_dao.get_request_by_id(request_id)
        if request["status"] in ["Accepted", "Cancelled"]:
            raise Exception("Cannot update a request that has been accepted or cancelled.")
        try:
            self.requests_dao.update_request(request_id, update_fields)
            return self.requests_dao.get_request_by_id(request_id)
        except Exception as e:
            self.logger.error(f"Error updating tutor request: {e}")
            raise e
        

    def delete_request(self, request_id, user, college):
        if not user or not college:
            raise Exception("User and college information required.")
        request = self.requests_dao.get_request_by_id(request_id)
        if not request or request.get("studentId") != user or request.get("collegeId") != college:
            raise Exception("Request not found.")
        if request["status"] in ["Accepted", "Cancelled"]:
            raise Exception("Cannot delete a request that has been accepted or cancelled.")
        try:
            result = self.requests_dao.delete_owned_request(request_id, user, college)
            if result.deleted_count != 1:
                raise Exception("Request not found or can no longer be deleted.")
            self.logger.info(f"Deleted tutor request with ID: {request_id}")
            self.proposals_dao.delete_proposals_by_request_id(request_id)
            return True
        except Exception:
            self.logger.exception(f"Error deleting tutor request: {request_id}")
            raise