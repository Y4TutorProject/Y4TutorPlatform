"""Run as python -m sessions_svc.worker. Completes ended sessions and sends saved events."""
import logging
import signal
from datetime import datetime, timezone
from threading import Event

import requests

from sessions_svc.app import create_app
from sessions_svc.events_client import SESSION_COMPLETED, events_to_send, send_event
from sessions_svc.models.Session import Session
from sessions_svc.objects.SessionStatus import SessionStatus

logger = logging.getLogger("sessions_worker")


def complete_ended(dao, config, now):
    """Complete booked sessions once their scheduled end time has passed."""
    for session_id in dao.list_ended(now.isoformat()):
        dao.finish_session(session_id, SessionStatus.COMPLETED, events_to_send(config, SESSION_COMPLETED))


def send_saved_events(dao, config):
    """Send every saved event. Returns whether they were all accepted."""
    all_sent = True
    for data in dao.list_with_events():
        failed = set()  # later events wait for an earlier one to the same service, so they arrive in order
        for entry in data["events"]:
            if not config.get(entry["target"]) or entry["target"] in failed:
                continue
            try:
                send_event(config, entry["event"], entry["target"], Session(data))
            except requests.RequestException as error:
                logger.warning("Failed to send %s to %s (%s)", entry["event"], entry["target"], type(error).__name__)
                all_sent = False
                failed.add(entry["target"])
                continue
            dao.remove_event(data["id"], entry)
    return all_sent


def main():
    logging.basicConfig(level=logging.INFO)
    stopping = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    app = create_app()
    dao = app.extensions["sessions_dao"]
    while not stopping.is_set():
        all_sent = False
        try:
            complete_ended(dao, app.config, datetime.now(timezone.utc))
            all_sent = send_saved_events(dao, app.config)
        except Exception as error:
            logger.error("Sessions worker could not finish (%s).", type(error).__name__)
        stopping.wait(2 if all_sent else 15)


if __name__ == "__main__":
    main()
