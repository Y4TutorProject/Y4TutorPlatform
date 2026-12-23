import pytest

from notification_svc import create_app
from notification_svc.notification_service import NotificationService


class StubStore:
    def __init__(self):
        self.connected = False
        self.indexes_ready = False

    def connect_to_database(self):
        self.connected = True

    def ensure_indexes(self):
        self.indexes_ready = True


def test_create_app_initializes_store_and_notification_service():
    store = StubStore()

    app = create_app(config={"SECRET_KEY": "s" * 32}, dao=store)

    assert store.connected
    assert store.indexes_ready
    assert app.extensions["notification_dao"] is store
    assert isinstance(app.extensions["notification_service"], NotificationService)
    response = app.test_client().get("/not-configured-yet")
    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_create_app_requires_a_secret():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(config={}, dao=StubStore())
