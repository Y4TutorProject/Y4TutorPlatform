"""Run as python -m sessions_svc.worker. Completes ended sessions and sends saved events."""
import logging
import signal
from datetime import datetime, timezone
from threading import Event

import requests

from sessions_svc.app import PENDING_CHANGE_NOTICE, create_app
from sessions_svc.events_client import SESSION_CANCELLED, SESSION_COMPLETED, events_to_send, send_event
from sessions_svc.models.Session import Session
from sessions_svc.objects.SessionStatus import SessionStatus

logger = logging.getLogger("sessions_worker")


def complete_ended(dao, config, now):
    """Complete booked sessions once their scheduled end time has passed."""
    for session_id in dao.list_ended(now.isoformat()):
        dao.finish_session(session_id, SessionStatus.COMPLETED, events_to_send(config, SESSION_COMPLETED))


def cancel_unanswered(dao, config, now):
    """A student asked to reschedule instead of cancelling, and nothing was agreed before the start.

    The session is cancelled as they asked, with their refund worked out from when they asked.
    """
    for session in dao.list_unanswered_cancellations(now.replace(microsecond=0).isoformat()):
        dao.finish_session(session.id, SessionStatus.CANCELLED, events_to_send(config, SESSION_CANCELLED),
                           cancelledBy="student", cancelledAt=now.isoformat(), reschedule=None,
                           cancelNoticeFrom=session.reschedule.get("cancelAskedAt") or now.isoformat(),
                           cancelledAfterReview=False)


def mark_pending_changes(dao, now):
    """Tell tutors not to attend held sessions starting in the next 72 hours. The dashboard shows the alert."""
    for session in dao.mark_pending_change((now + PENDING_CHANGE_NOTICE).replace(microsecond=0).isoformat(),
                                          now.replace(microsecond=0).isoformat()):
        logger.info("Session %s is on hold and starts within 72 hours", session.id)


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
            now = datetime.now(timezone.utc)
            cancel_unanswered(dao, app.config, now)
            complete_ended(dao, app.config, now)
            mark_pending_changes(dao, now)
            all_sent = send_saved_events(dao, app.config)
        except Exception as error:
            logger.error("Sessions worker could not finish (%s).", type(error).__name__)
        stopping.wait(2 if all_sent else 15)


if __name__ == "__main__":
    main()
