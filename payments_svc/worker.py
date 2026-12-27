"""Run as python -m payments_svc.worker. Books paid sessions and makes refunds, trying again if one fails."""
import logging
import signal
from datetime import datetime, timezone
from threading import Event

from payments_svc.app import create_app
from payments_svc.providers.PaymentProvider import ProviderError
from payments_svc.sessions_client import SessionsClient, SessionsUnavailable

logger = logging.getLogger("payments_worker")


def book_paid_sessions(dao, sessions):
    """Create the session for each new payment, or refund it if the session can no longer be booked."""
    all_done = True
    for payment in dao.list_by_status("confirming"):
        try:
            booked = sessions.confirm(payment["sessionId"])
        except SessionsUnavailable as error:
            logger.warning("Could not confirm session %s (%s)", payment["sessionId"], error)
            all_done = False
            continue
        if booked:
            dao.session_confirmed(payment["sessionId"])
        else:
            dao.start_refund(payment["sessionId"], ["confirming"], "not_booked")
    return all_done


def make_refunds(dao, provider, now):
    all_done = True
    dao.end_refund_reviews(now)
    for payment in dao.list_by_status("refund_pending"):
        try:
            provider.refund(payment["providerPaymentId"])
        except ProviderError as error:
            logger.warning("Could not refund session %s (%s)", payment["sessionId"], error)
            all_done = False
            continue
        dao.refund_made(payment["sessionId"], now)
    for session_id, provider_payment_id in dao.list_duplicates():
        try:
            provider.refund(provider_payment_id)
        except ProviderError as error:
            logger.warning("Could not refund an extra payment for session %s (%s)", session_id, error)
            all_done = False
            continue
        dao.duplicate_refunded(session_id, provider_payment_id)
    return all_done


def main():
    logging.basicConfig(level=logging.INFO)
    stopping = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    app = create_app()
    dao, provider = app.extensions["payments_dao"], app.extensions["payment_provider"]
    sessions = SessionsClient(app.config["SESSIONS_API_URL"], app.config["EVENTS_SHARED_SECRET"])
    while not stopping.is_set():
        all_done = False
        try:
            now = datetime.now(timezone.utc)
            booked = book_paid_sessions(dao, sessions)
            refunded = make_refunds(dao, provider, now)
            dao.end_dispute_periods(now)
            all_done = booked and refunded
        except Exception as error:
            logger.error("Payments worker could not finish (%s).", type(error).__name__)
        stopping.wait(2 if all_done else 15)


if __name__ == "__main__":
    main()
