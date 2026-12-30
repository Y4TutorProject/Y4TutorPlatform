"""Selection and decline transitions.

The "mongomock" cases check the rules without transactions. The "replica" cases
also check atomicity and concurrency, and run only when MONGO_TXN_TEST_URI
points at a disposable replica set.
"""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import mongomock
import pytest
from pymongo.errors import OperationFailure, PyMongoError

from student_request_svc.app import create_app
from student_request_svc.request_proposal_dao.ProposalsDAO import MongoProposalsDAO
from student_request_svc.request_proposal_dao.RequestsDAO import MongoRequestsDAO
from tests.test_request_authorization import signed

STUDENT = {}
TUTOR = {"user_id": "tutor-a", "roles": ["tutor"]}
NEW_TUTOR = {"user_id": "tutor-new", "roles": ["tutor"]}
INITIAL = ("Open", None, {
    "a": "Pending", "b": "Pending", "c": "Pending",
    "old": "Rejected", "gone": "Withdrawn",
})


@pytest.fixture(params=["mongomock", "replica"])
def env(request):
    db_name = f"txn_test_{uuid.uuid4().hex}"
    if request.param == "replica":
        uri = os.getenv("MONGO_TXN_TEST_URI")
        if not uri:
            pytest.skip("MONGO_TXN_TEST_URI is not set")
        requests_dao = MongoRequestsDAO(uri=uri, db_name=db_name)
        proposals_dao = MongoProposalsDAO(db_name=db_name, client=requests_dao.client)
    else:
        db = mongomock.MongoClient()[db_name]
        requests_dao = MongoRequestsDAO.__new__(MongoRequestsDAO)
        requests_dao.collection = db.requests
        requests_dao.run_transaction = lambda callback: callback(None)
        proposals_dao = MongoProposalsDAO.__new__(MongoProposalsDAO)
        proposals_dao.client = db.client
        proposals_dao.collection = db.proposals
    app = create_app(
        {"TESTING": True, "DASHBOARD_SHARED_SECRET": "test-secret"},
        requests_dao=requests_dao, proposals_dao=proposals_dao,
    )
    requests_dao.collection.insert_one({
        "id": "r1", "studentId": "student-1", "collegeId": "college-1",
        "status": "Open", "acceptedProposalId": None,
    })
    proposals_dao.collection.insert_many([
        {"id": name, "requestId": "r1", "tutorId": f"tutor-{name}", "status": status}
        for name, status in INITIAL[2].items()
    ])
    yield app, request.param
    if request.param == "replica":
        requests_dao.client.drop_database(db_name)
        requests_dao.client.close()


def post(app, proposal_id, action, user):
    return signed(app.test_client(), "POST", f"/proposals/{proposal_id}/{action}", user)


def send(app):
    return signed(app.test_client(), "POST", "/proposals/create_proposal",
                  NEW_TUTOR, {"requestId": "r1"})


def state(app):
    tutoring_request = app.extensions["requests_dao"].collection.find_one({"id": "r1"})
    proposals = app.extensions["proposals_dao"].collection.find()
    return (
        tutoring_request["status"], tutoring_request["acceptedProposalId"],
        {p["id"]: p["status"] for p in proposals},
    )


def test_select_then_decline_restores_only_that_selections_rejections(env):
    app, _ = env
    selected = post(app, "a", "select", STUDENT)
    assert selected.status_code == 200
    assert selected.json == {
        "requestId": "r1", "requestStatus": "Accepted", "acceptedProposalId": "a",
        "proposalId": "a", "proposalStatus": "Accepted",
    }
    assert state(app) == ("Accepted", "a", {
        "a": "Accepted", "b": "Rejected", "c": "Rejected",
        "old": "Rejected", "gone": "Withdrawn",
    })
    assert post(app, "a", "select", STUDENT).json == selected.json
    assert post(app, "b", "select", STUDENT).status_code == 409
    listed = signed(app.test_client(), "GET", "/proposals/r1", STUDENT)
    assert all("rejectedBySelectionId" not in p for p in listed.json)

    declined = post(app, "a", "decline", TUTOR)
    assert declined.status_code == 200
    assert declined.json == {"requestId": "r1", "proposalId": "a", "proposalStatus": "Rejected"}
    reopened = ("Open", None, {**INITIAL[2], "a": "Rejected"})
    assert state(app) == reopened
    assert post(app, "a", "decline", TUTOR).json == declined.json
    assert post(app, "a", "select", STUDENT).status_code == 409
    assert state(app) == reopened

    # A delayed decline retry must not disturb a newer selection.
    assert post(app, "b", "select", STUDENT).status_code == 200
    current = state(app)
    assert post(app, "a", "decline", TUTOR).status_code == 200
    assert state(app) == current


@pytest.mark.parametrize("proposal_id, action, user, code", [
    ("a", "select", {"user_id": "other"}, 404),
    ("a", "select", {"college_id": "other"}, 404),
    ("a", "select", TUTOR, 403),
    ("missing", "select", STUDENT, 404),
    ("old", "select", STUDENT, 409),
    ("gone", "select", STUDENT, 409),
    ("a", "decline", {**TUTOR, "user_id": "tutor-b"}, 404),
    ("a", "decline", {**TUTOR, "college_id": "other"}, 404),
    ("a", "decline", STUDENT, 403),
    ("missing", "decline", TUTOR, 404),
    ("a", "decline", TUTOR, 409),
])
def test_refused_transitions_change_nothing(env, proposal_id, action, user, code):
    app, _ = env
    response = post(app, proposal_id, action, user)
    assert response.status_code == code
    assert response.json["error"]
    assert state(app) == INITIAL


def test_unsigned_transitions_are_rejected(env):
    app, _ = env
    for action in ("select", "decline"):
        assert app.test_client().post(f"/proposals/a/{action}").status_code == 401
    assert state(app) == INITIAL


def test_database_failure_returns_503(env, monkeypatch):
    app, _ = env

    def fail(callback):
        raise PyMongoError("unavailable")

    monkeypatch.setattr(app.extensions["requests_dao"], "run_transaction", fail)
    assert post(app, "a", "select", STUDENT).status_code == 503
    assert post(app, "a", "decline", TUTOR).status_code == 503


@pytest.mark.parametrize("action", ["select", "decline"])
def test_failure_part_way_rolls_back(env, monkeypatch, action):
    app, backend = env
    if backend != "replica":
        pytest.skip("rollback needs real transactions")
    if action == "decline":
        assert post(app, "a", "select", STUDENT).status_code == 200
    before = state(app)
    proposals_dao = app.extensions["proposals_dao"]
    original = proposals_dao.transition_proposals
    calls = []

    def fail_second_write(*args):
        calls.append(args)
        if len(calls) == 2:
            raise OperationFailure("injected")
        return original(*args)

    monkeypatch.setattr(proposals_dao, "transition_proposals", fail_second_write)
    user = STUDENT if action == "select" else TUTOR
    assert post(app, "a", action, user).status_code == 503
    assert state(app) == before


def test_concurrent_selections_have_one_winner(env):
    app, backend = env
    if backend != "replica":
        pytest.skip("concurrency needs real transactions")
    with ThreadPoolExecutor(3) as pool:
        codes = list(pool.map(
            lambda name: post(app, name, "select", STUDENT).status_code, "abc"
        ))
    assert sorted(codes) == [200, 409, 409]
    status, accepted, proposals = state(app)
    assert status == "Accepted"
    assert [name for name, value in proposals.items() if value == "Accepted"] == [accepted]
    assert "Pending" not in proposals.values()


def test_proposal_sent_during_selection_is_not_left_pending(env):
    app, backend = env
    if backend != "replica":
        pytest.skip("concurrency needs real transactions")
    with ThreadPoolExecutor(2) as pool:
        sent = pool.submit(send, app)
        selected = pool.submit(post, app, "a", "select", STUDENT)
        assert selected.result().status_code == 200
        assert sent.result().status_code in (201, 400)
    assert "Pending" not in state(app)[2].values()


def test_withdraw_cannot_overwrite_a_newer_selection(env):
    app, _ = env
    assert post(app, "a", "select", STUDENT).status_code == 200
    assert not app.extensions["proposals_dao"].withdraw_proposal("a", "tutor-a")
    assert state(app)[2]["a"] == "Accepted"


@pytest.mark.parametrize("error", [
    OperationFailure("Transaction numbers are only allowed on a replica set", 20),
    PyMongoError("unavailable"),
])
def test_send_proposal_fails_closed_when_transaction_fails(env, monkeypatch, error):
    app, _ = env

    def fail(callback):
        raise error

    monkeypatch.setattr(app.extensions["requests_dao"], "run_transaction", fail)
    response = send(app)
    assert response.status_code == 503
    assert response.json["error"]
    assert state(app) == INITIAL


def test_duplicate_proposal_is_a_conflict(env):
    app, _ = env
    # mongomock and the replica both enforce the unique index created at startup.
    assert send(app).status_code == 201
    assert send(app).status_code == 409
    assert len(state(app)[2]) == len(INITIAL[2]) + 1
