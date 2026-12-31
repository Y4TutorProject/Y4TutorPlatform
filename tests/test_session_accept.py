"""Accepting a session creates it in sessions_svc before anything is marked Accepted."""

import hashlib
import hmac
import json
from unittest.mock import Mock, patch

import mongomock
import pytest
import requests

from student_request_svc.models.Proposal import Proposal
from student_request_svc.request_proposal_dao.ProposalsDAO import MongoProposalsDAO
from student_request_svc.request_proposal_dao.RequestsDAO import MongoRequestsDAO
from student_request_svc.request_proposal_service import ProposalTransitionError, RequestProposalService


@pytest.fixture
def service():
    db = mongomock.MongoClient().db
    requests_dao = MongoRequestsDAO.__new__(MongoRequestsDAO)
    requests_dao.collection = db.requests
    proposals_dao = MongoProposalsDAO.__new__(MongoProposalsDAO)
    proposals_dao.collection = db.proposals
    db.requests.insert_one({
        "id": "r1", "studentId": "s1", "moduleId": "m1", "budget": 25,
        "preferredTime": "2030-06-01T14:00", "status": "Pending_Confirmation",
    })
    db.proposals.insert_one({
        "id": "p1", "requestId": "r1", "tutorId": "t1", "status": "Pending_Confirmation",
    })
    service = RequestProposalService(requests_dao, proposals_dao)
    service.config = {"SESSION_API_URL": "http://sessions.test", "STUDENT_REQUESTS_SHARED_SECRET": "secret"}
    return service


def statuses(service):
    return (service.get_request_by_id("r1")["status"], service.get_proposal_by_id("p1")["status"])


def test_accept_sends_a_signed_session_then_marks_accepted(service):
    with patch("student_request_svc.request_proposal_service.requests.post", return_value=Mock(status_code=201)) as post:
        service.session_accepted("r1", "p1", "t1")

    body = post.call_args.kwargs["data"]
    assert post.call_args.kwargs["headers"]["X-Student-Requests-Signature"] == hmac.new(
        b"secret", body, hashlib.sha256).hexdigest()
    assert json.loads(body) == {
        "id": "p1", "request_id": "r1", "tutorId": "t1", "studentId": "s1", "moduleId": "m1",
        "startTime": "2030-06-01T14:00:00+01:00", "endTime": "2030-06-01T15:00:00+01:00", "price": 2500,
    }
    assert statuses(service) == ("Accepted", "Accepted")
    assert service.get_request_by_id("r1")["updatedAt"].endswith("+00:00")


@pytest.mark.parametrize("outcome", [
    {"return_value": Mock(status_code=401, text="Unauthorized")},
    {"side_effect": requests.ConnectionError()},
])
def test_failed_session_leaves_statuses_pending(service, outcome):
    with patch("student_request_svc.request_proposal_service.requests.post", **outcome), \
            pytest.raises(ProposalTransitionError) as error:
        service.session_accepted("r1", "p1", "t1")

    assert error.value.status_code == 502
    assert statuses(service) == ("Pending_Confirmation", "Pending_Confirmation")


def test_another_tutor_cannot_accept(service):
    with patch("student_request_svc.request_proposal_service.requests.post") as post, \
            pytest.raises(ProposalTransitionError):
        service.session_accepted("r1", "p1", "someone-else")

    post.assert_not_called()


def test_new_proposal_has_utc_timestamps():
    proposal = Proposal(id="p", requestId="r", tutorId="t")

    assert proposal.createdAt.endswith("+00:00")
    assert proposal.updatedAt == proposal.createdAt
