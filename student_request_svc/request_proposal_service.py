"""Request proposal service

TEMP notes for service
- Only one proposal can be accepted, updated in a single transaction.
- Accepting marks the other pending proposals Rejected.
- Cancelled or accepted requests take no new proposals.
- Only the owner can edit, cancel or decide on a request.
- Rejected proposals are kept, not deleted.
"""

from models.Request import TutoringRequest
from models.Proposal import Proposal
from app_logger import get_logger

class RequestProposalService:
    def __init__(self, requests_dao, proposals_dao):
        self.requests_dao = requests_dao
        self.proposals_dao = proposals_dao
        self.logger = get_logger(__name__)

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
        pass

    def get_my_proposals(self, tutor_id):
        # Logic to get all proposals sent by the tutor
        pass

    def accept_proposal(self, proposal_id, request_id):
        # Logic to accept a proposal, ensure only the owner of the request can accept it
        pass   

    def reject_proposal(self, proposal_id):
        # Logic to reject a proposal, ensure only the owner of the request can reject it
        pass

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