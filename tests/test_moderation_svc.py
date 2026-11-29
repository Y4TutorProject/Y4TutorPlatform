import mongomock
import pytest

from moderation_svc.app import create_app
from moderation_svc.moderation_dao.MongoModerationDAO import MongoModerationDAO


@pytest.fixture
def dao(monkeypatch):
    monkeypatch.setattr(
        "moderation_svc.moderation_dao.MongoModerationDAO.MongoClient", mongomock.MongoClient,
    )
    return MongoModerationDAO(uri="mongodb://localhost")


@pytest.fixture
def client(dao):
    return create_app({"TESTING": True}, dao=dao).test_client()


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json == {"status": "healthy"}


def test_setup_creates_unique_report_and_ticket_ids(dao):
    dao.setup_database()
    for collection in (dao.reports, dao.tickets):
        unique_id = [index for index in collection.index_information().values() if index["key"] == [("id", 1)]]
        assert unique_id and unique_id[0]["unique"] is True


def test_dao_uses_configured_database_name(monkeypatch):
    monkeypatch.setattr(
        "moderation_svc.moderation_dao.MongoModerationDAO.MongoClient", mongomock.MongoClient,
    )
    monkeypatch.setenv("MONGO_DB_NAME", "other_db")
    assert MongoModerationDAO(uri="mongodb://localhost").db.name == "other_db"
