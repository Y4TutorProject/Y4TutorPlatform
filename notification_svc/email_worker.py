"""Deliver queued batch emails from the notification outbox."""

import logging
import os
import time
import uuid
from functools import partial

from pymongo.errors import PyMongoError

from .Models.NotificationDefinitions import build_notification_content
from .notifications_dao.mongo_notification_dao import BatchEmailStateError, MongoNotificationDAO
from .send_email import send_email_notification
from .users_client import UserLookupError, lookup_notification_email

logger = logging.getLogger(__name__)


class EmailWorker:
    def __init__(self, store, email_lookup):
        self.store = store
        self.email_lookup = email_lookup

    def process_one(self):
        token = str(uuid.uuid4())
        job = self.store.claim_batch_email(token)
        if job is None:
            return False
        try:
            address = self.email_lookup(job["recipient_id"])
            if not isinstance(address, str) or not address.strip():
                raise UserLookupError("User lookup returned an invalid email.")
            subject, body = build_notification_content(
                job["type"], {**job["payload"], "link": job["link"]}
            )
            send_email_notification(address, subject, body)
        except (UserLookupError, OSError):
            logger.exception("Batch email delivery failed; scheduling retry")
            delay = min(300, 10 * 2 ** min(job["batch_email_attempts"] - 1, 5))
            self.store.finish_batch_email(job["_id"], token, sent=False, retry_delay=delay)
        else:
            self.store.finish_batch_email(job["_id"], token, sent=True)
        return True


def main():
    logging.basicConfig(level=logging.INFO)
    store = MongoNotificationDAO()
    store.connect_to_database()
    store.ensure_indexes()
    worker = EmailWorker(
        store,
        partial(
            lookup_notification_email,
            os.getenv("USERS_API_URL", "http://users_svc:5000"),
            os.getenv("NOTIFICATION_USER_LOOKUP_TOKEN", ""),
        ),
    )
    while True:
        try:
            if worker.process_one():
                continue
        except (PyMongoError, BatchEmailStateError):
            logger.exception("Batch email worker could not access the outbox")
        time.sleep(5)


if __name__ == "__main__":
    main()
