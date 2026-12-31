import hashlib
import hmac
import json
import time
import uuid

import mongomock
import pytest
from pymongo.errors import PyMongoError

from student_request_svc.app import create_app
from student_request_svc.request_proposal_dao.ProposalsDAO import MongoProposalsDAO
from student_request_svc.request_proposal_dao.RequestsDAO import MongoRequestsDAO


@pytest.fixture
def api():
    db = mongomock.MongoClient().student_requests
    requests_dao = MongoRequestsDAO.__new__(MongoRequestsDAO)
    requests_dao.collection = db.requests
    proposals_dao = MongoProposalsDAO.__new__(MongoProposalsDAO)
    proposals_dao.client = db.client
    proposals_dao.collection = db.proposals
    app = create_app(
        {"TESTING": True, "DASHBOARD_SHARED_SECRET": "test-secret"},
        requests_dao=requests_dao,
        proposals_dao=proposals_dao,
    )
    return app.test_client(), db.requests


def signed(client, method, path, user, payload=None):
    context = json.dumps({
        "user_id": user.get("user_id", "student-1"),
        "college_id": user.get("college_id", "college-1"),
        "roles": user.get("roles", ["student"]),
        "tutor_modules": user.get("tutor_modules", []),
        "issued_at": user.get("issued_at", int(time.time())),
        "nonce": user.get("nonce", uuid.uuid4().hex),
    }, separators=(",", ":"))
    body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode()
    message = b"\n".join([method.encode(), path.encode(), context.encode(), body])
    signature = hmac.new(b"test-secret", message, hashlib.sha256).hexdigest()
    return client.open(
        path, method=method, data=body,
        headers={"X-Request-Context": context, "X-Dashboard-Signature": signature,
                 "Content-Type": "application/json"},
    )


def test_signature_and_context_are_required_and_bound_to_request(api):
    client, _ = api
    assert client.get("/requests/student-1").status_code == 401
    assert signed(client, "GET", "/requests/student-1", {"issued_at": 1}).status_code == 401
    context = json.dumps({"user_id": "student-1"})
    assert client.get("/requests/student-1", headers={
        "X-Request-Context": context, "X-Dashboard-Signature": "invalid",
    }).status_code == 401
    body = b'{"moduleId":"module-1"}'
    assert client.put("/requests/request-1", data=body, headers={
        "X-Request-Context": context,
        "X-Dashboard-Signature": hmac.new(
            b"test-secret", b"GET\n/requests/student-1\n" + context.encode() + b"\n",
            hashlib.sha256,
        ).hexdigest(),
        "Content-Type": "application/json",
    }).status_code == 401


def test_signed_context_cannot_be_replayed(api):
    client, _ = api
    user = {"nonce": "a" * 32}
    assert signed(client, "GET", "/requests/student-1", user).status_code == 200
    assert signed(client, "GET", "/requests/student-1", user).status_code == 401


def test_nonce_store_failure_denies_request(api, monkeypatch):
    client, collection = api

    def fail_nonce_storage(*args):
        raise PyMongoError("unavailable")

    monkeypatch.setattr(
        client.application.extensions["requests_dao"], "register_auth_nonce", fail_nonce_storage
    )
    response = signed(client, "POST", "/requests", {}, {
        "moduleId": "module-1", "description": "Help", "preferredTime": "Friday",
        "location": "Library",
    })
    assert response.status_code == 503
    assert collection.count_documents({}) == 0


def test_student_create_cannot_spoof_owner_or_status(api):
    client, collection = api
    data = {"moduleId": "module-1", "description": "Help", "preferredTime": "Friday",
            "location": "Library"}
    assert signed(client, "POST", "/requests", {}, {**data, "studentId": "other"}).status_code == 403
    assert signed(client, "POST", "/requests", {}, {**data, "status": "Accepted"}).status_code == 400
    assert signed(client, "POST", "/requests", {"roles": ["tutor"]}, data).status_code == 403
    response = signed(client, "POST", "/requests", {}, data)
    assert response.status_code == 201
    assert response.json["studentId"] == "student-1"
    assert response.json["collegeId"] == "college-1"
    assert collection.count_documents({}) == 1


def test_student_and_tutor_reads_are_filtered_by_identity_college_and_modules(api):
    client, collection = api
    collection.insert_many([
        {"id": "one", "studentId": "student-1", "collegeId": "college-1", "moduleId": "m1"},
        {"id": "two", "studentId": "student-1", "collegeId": "college-1", "moduleId": "m2"},
        {"id": "three", "studentId": "student-1", "collegeId": "college-2", "moduleId": "m1"},
    ])
    owner = signed(client, "GET", "/requests/student-1", {})
    assert {item["id"] for item in owner.json} == {"one", "two"}
    assert signed(client, "GET", "/requests/student-1", {"user_id": "other"}).status_code == 403
    tutor = {"user_id": "tutor-1", "roles": ["tutor"], "tutor_modules": ["m1"]}
    assert [item["id"] for item in signed(client, "GET", "/requests/student-1", tutor).json] == ["one"]
    tutor["tutor_modules"] = []
    assert signed(client, "GET", "/requests/student-1", tutor).json == []


def test_only_owner_can_update_editable_fields_and_open_request(api):
    client, collection = api
    collection.insert_one({
        "id": "request-1", "studentId": "student-1", "collegeId": "college-1",
        "moduleId": "m1", "status": "Open",
    })
    path = "/requests/request-1"
    assert signed(client, "PUT", path, {"user_id": "other"}, {"location": "Home"}).status_code == 404
    assert signed(client, "PUT", path, {"roles": ["tutor"]}, {"location": "Home"}).status_code == 403
    assert signed(client, "PUT", path, {}, {"studentId": "other"}).status_code == 400
    assert signed(client, "PUT", path, {}, {"status": "Accepted"}).status_code == 400
    assert signed(client, "PUT", path, {}, {"location": "Home"}).json["location"] == "Home"
    collection.update_one({"id": "request-1"}, {"$set": {"status": "Accepted"}})
    assert signed(client, "PUT", path, {}, {"location": "Elsewhere"}).status_code == 404


def test_request_proposals_are_visible_only_to_owner_in_same_college(api):
    client, collection = api
    collection.insert_one({
        "id": "request-1", "studentId": "student-1", "collegeId": "college-1",
        "status": "Open",
    })
    proposals = client.application.extensions["proposals_dao"].collection
    proposals.insert_one({"id": "proposal-1", "requestId": "request-1", "tutorId": "tutor-1"})
    path = "/proposals/request-1"

    assert client.get(path).status_code == 401
    assert signed(client, "GET", path, {"user_id": "other"}).status_code == 404
    assert signed(client, "GET", path, {"college_id": "other"}).status_code == 404
    assert signed(client, "GET", path, {"roles": ["tutor"]}).status_code == 404
    response = signed(client, "GET", path, {})
    assert response.status_code == 200
    assert [proposal["id"] for proposal in response.json] == ["proposal-1"]


def test_only_owner_can_delete_open_request_and_its_proposals(api):
    client, collection = api
    collection.insert_one({
        "id": "request-1", "studentId": "student-1", "collegeId": "college-1",
        "status": "Open",
    })
    proposals = client.application.extensions["proposals_dao"].collection
    proposals.insert_one({"id": "proposal-1", "requestId": "request-1"})

    denied = signed(
        client, "DELETE", "/requests/request-1", {"user_id": "other"}
    )
    assert denied.status_code == 400
    assert collection.find_one({"id": "request-1"})

    deleted = signed(client, "DELETE", "/requests/request-1", {})
    assert deleted.status_code == 204
    assert collection.find_one({"id": "request-1"}) is None
    assert proposals.count_documents({"requestId": "request-1"}) == 0


def test_cannot_delete_accepted_or_cancelled_request(api):
    client, collection = api
    for status in ("Accepted", "Cancelled"):
        request_id = f"request-{status.lower()}"
        collection.insert_one({
            "id": request_id, "studentId": "student-1", "collegeId": "college-1",
            "status": status,
        })
        response = signed(client, "DELETE", f"/requests/{request_id}", {})
        assert response.status_code == 400
        assert collection.find_one({"id": request_id})


def test_dashboard_client_signature_works_with_service(api, monkeypatch):
    from flask import Flask, g
    from dashboard_svc.student_requests_client import student_requests_request

    client, _ = api
    dashboard = Flask("dashboard-test")
    dashboard.config.update(
        DASHBOARD_SHARED_SECRET="test-secret",
        STUDENT_REQUEST_API_URL="http://requests.test",
    )

    def transport(method, url, data, headers, **kwargs):
        return client.open(url.replace("http://requests.test", ""), method=method,
                           data=data, headers=headers)

    monkeypatch.setattr("dashboard_svc.student_requests_client.requests.request", transport)
    with dashboard.test_request_context():
        g.user = {"id": "student-1", "college_id": "college-1", "roles": ["student"]}
        created = student_requests_request("POST", "/requests", {
            "moduleId": "m1", "description": "Help", "preferredTime": "Friday",
            "location": "Library",
        })
        assert created.status_code == 201
        listed = student_requests_request("GET", "/requests/student-1")
        assert [item["id"] for item in listed.json] == [created.json["id"]]
