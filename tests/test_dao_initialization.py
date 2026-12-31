import unittest
import hashlib
import hmac
import json
import time
import uuid
from unittest.mock import Mock, call, patch

from pymongo.errors import PyMongoError

from student_request_svc.app import create_app
from student_request_svc.request_proposal_dao.RequestsDAO import MongoRequestsDAO


class DAOInitializationTests(unittest.TestCase):
    def test_app_connects_and_creates_indexes_for_both_daos(self):
        requests_dao = Mock()
        proposals_dao = Mock()

        app = create_app(requests_dao=requests_dao, proposals_dao=proposals_dao)

        for dao in (requests_dao, proposals_dao):
            self.assertEqual(
                dao.method_calls,
                [call.connect_to_database(), call.ensure_indexes()],
            )
        self.assertIs(app.extensions["requests_dao"], requests_dao)
        self.assertIs(app.extensions["proposals_dao"], proposals_dao)
        service = app.config["request_proposal_service"]
        self.assertIs(service.requests_dao, requests_dao)
        self.assertIs(service.proposals_dao, proposals_dao)

    def test_create_request_returns_json_after_inserting(self):
        requests_dao = Mock()
        app = create_app(
            config={"DASHBOARD_SHARED_SECRET": "test-secret"},
            requests_dao=requests_dao, proposals_dao=Mock(),
        )
        payload = {
            "studentId": "student-1",
            "collegeId": "college-1",
            "moduleId": "module-1",
            "description": "Help with Python",
            "preferredTime": "2027-01-15T14:00:00",
            "location": "Library",
        }

        context = json.dumps({
            "user_id": "student-1", "college_id": "college-1", "roles": ["student"],
            "tutor_modules": [], "issued_at": int(time.time()), "nonce": uuid.uuid4().hex,
        }, separators=(",", ":"))
        body = json.dumps(payload).encode()
        message = b"\n".join([b"POST", b"/requests", context.encode(), body])
        signature = hmac.new(b"test-secret", message, hashlib.sha256).hexdigest()
        response = app.test_client().post(
            "/requests", data=body,
            headers={"Content-Type": "application/json", "X-Request-Context": context,
                     "X-Dashboard-Signature": signature},
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json["id"])
        self.assertEqual(response.json["status"], "Open")
        self.assertIsNone(response.json["acceptedProposalId"])
        saved_request = requests_dao.create_request.call_args.args[0]
        self.assertEqual(response.json, saved_request.to_dict())

    @patch("student_request_svc.app.MongoProposalsDAO")
    @patch("student_request_svc.app.MongoRequestsDAO")
    def test_app_passes_database_config_to_daos(self, requests_class, proposals_class):
        config = {"MONGO_URI": "mongodb://example.test", "MONGO_DB_NAME": "test_db"}

        app = create_app(config=config)

        requests_class.assert_called_once_with(
            uri=config["MONGO_URI"], db_name=config["MONGO_DB_NAME"]
        )
        proposals_class.assert_called_once_with(
            uri=config["MONGO_URI"], db_name=config["MONGO_DB_NAME"],
            client=requests_class.return_value.client,
        )
        self.assertIs(app.extensions["requests_dao"], requests_class.return_value)
        self.assertIs(app.extensions["proposals_dao"], proposals_class.return_value)

    @patch("student_request_svc.app.get_logger")
    def test_database_failure_is_logged_and_reraised(self, get_logger):
        requests_dao = Mock()
        requests_dao.connect_to_database.side_effect = PyMongoError("connection error")

        with self.assertRaisesRegex(PyMongoError, "connection error"):
            create_app(requests_dao=requests_dao, proposals_dao=Mock())

        get_logger.return_value.exception.assert_called_once_with(
            "Failed to initialize the student request database"
        )

    def test_app_does_not_ignore_index_creation_failure(self):
        requests_dao = Mock()
        requests_dao.ensure_indexes.side_effect = RuntimeError("index error")

        with self.assertRaisesRegex(RuntimeError, "index error"):
            create_app(requests_dao=requests_dao, proposals_dao=Mock())

    def test_request_reads_exclude_mongodb_id(self):
        dao = MongoRequestsDAO.__new__(MongoRequestsDAO)
        dao.collection = Mock()
        dao.collection.find.return_value = [{"id": "request-1"}]
        dao.collection.find_one.return_value = {"id": "request-1"}

        result = dao.get_request_by_id("request-1")
        self.assertEqual(result, {"id": "request-1"})
        dao.collection.find_one.assert_called_once_with(
            {"id": "request-1"}, {"_id": 0}
        )

        for method, field in (
            ("get_requests_by_student_id", "studentId"),
            ("get_requests_by_status", "status"),
            ("get_requests_by_request_id", "id"),
        ):
            with self.subTest(method=method):
                result = getattr(dao, method)("value")
                self.assertEqual(result, [{"id": "request-1"}])
                dao.collection.find.assert_called_with(
                    {field: "value"}, {"_id": 0}
                )

        result = dao.get_requests_by_module_id("college-1", "module-1")
        self.assertEqual(result, [{"id": "request-1"}])
        dao.collection.find.assert_called_with(
            {"collegeId": "college-1", "moduleId": "module-1"}, {"_id": 0}
        )


if __name__ == "__main__":
    unittest.main()
