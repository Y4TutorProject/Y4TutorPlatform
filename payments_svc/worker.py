"""Run as python -m payments_svc.worker. Books paid sessions, makes refunds and pays tutors, trying again if one fails."""
import logging
import signal
from datetime import datetime, timedelta, timezone
from threading import Event

from payments_svc.app import create_app
from payments_svc.moderation_client import ModerationClient, ModerationUnavailable
from payments_svc.payouts import start_monthly_payouts
from payments_svc.providers.PaymentProvider import PayoutRefused, ProviderError
from payments_svc.refund_watch import WINDOW, alerts_due, refund_events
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
    for payment in dao.list_by_status("partial_refund_pending"):
        try:
            provider.refund(payment["providerPaymentId"], payment["refundAmount"])
        except ProviderError as error:
            logger.warning("Could not make a partial refund for session %s (%s)", payment["sessionId"], error)
            all_done = False
            continue
        dao.partial_refund_made(payment["sessionId"], now)
    for session_id, provider_payment_id in dao.list_duplicates():
        try:
            provider.refund(provider_payment_id)
        except ProviderError as error:
            logger.warning("Could not refund an extra payment for session %s (%s)", session_id, error)
            all_done = False
            continue
        dao.duplicate_refunded(session_id, provider_payment_id)
    return all_done


def close_unanswered_complaints(dao, moderation, now):
    """Refund the student when the tutor did not answer their complaint in time, once its ticket is closed."""
    all_done = True
    for payment in dao.list_unanswered_complaints(now):
        try:
            moderation.complaint_unanswered(payment["disputeTicketId"])
        except ModerationUnavailable as error:
            logger.warning("Could not close the complaint for session %s (%s)", payment["sessionId"], error)
            all_done = False
            continue
        dao.complaint_unanswered(payment["sessionId"])
    return all_done


def watch_refunds(dao, moderation, now):
    """Raise an alert for each person or pair with too many recent refunds, then send unsent alerts to moderation."""
    since = (now - WINDOW).replace(microsecond=0).isoformat()
    events = [event for payment in dao.list_recent_refunds(now - WINDOW)
              for event in refund_events(payment) if event["at"] >= since]
    for alert in alerts_due(events):
        dao.save_alert(alert, now)
    all_done = True
    for alert in dao.list_unsent_alerts():
        try:
            moderation.refund_alert(alert)
        except ModerationUnavailable as error:
            logger.warning("Could not open the ticket for refund alert %s (%s)", alert["id"], error)
            all_done = False
            continue
        dao.alert_sent(alert["id"])
    return all_done


def save_card_fees(dao, provider):
    """Look up what Stripe charged for each payment, and when its money can be paid out."""
    all_done = True
    for payment in dao.list_missing_card_fees():
        try:
            dao.save_card_fee(payment["sessionId"], *provider.card_fee(payment["providerPaymentId"]))
        except ProviderError as error:
            logger.warning("Could not read the card fee for session %s (%s)", payment["sessionId"], error)
            all_done = False
    return all_done


def send_payouts(dao, provider, now):
    all_done = True
    dao.remove_stale_locks(now - timedelta(minutes=5))
    for payout in dao.list_pending_payouts():
        try:
            transfer_id = provider.send_payout(payout, dao.get_account(payout["tutorId"])["accountId"])
        except ProviderError as error:
            logger.warning("Could not send payout %s (%s)", payout["id"], error)
            if isinstance(error, PayoutRefused):
                dao.payout_refused(payout["id"])
            all_done = False
            continue
        dao.payout_sent(payout, transfer_id, now)
    return all_done


def main():
    logging.basicConfig(level=logging.INFO)
    stopping = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    app = create_app()
    dao, provider = app.extensions["payments_dao"], app.extensions["payment_provider"]
    sessions = SessionsClient(app.config["SESSIONS_API_URL"], app.config["EVENTS_SHARED_SECRET"])
    moderation = ModerationClient(app.config["MODERATION_API_URL"], app.config["MODERATION_SHARED_SECRET"])
    while not stopping.is_set():
        all_done = False
        try:
            now = datetime.now(timezone.utc)
            closed = close_unanswered_complaints(dao, moderation, now)
            booked = book_paid_sessions(dao, sessions)
            refunded = make_refunds(dao, provider, now)
            watched = watch_refunds(dao, moderation, now)
            dao.end_dispute_periods(now)
            fees_saved = save_card_fees(dao, provider)
            started = start_monthly_payouts(dao, provider, now)
            all_done = send_payouts(dao, provider, now) and booked and refunded and fees_saved and started and closed and watched
        except Exception as error:
            logger.error("Payments worker could not finish (%s).", type(error).__name__)
        stopping.wait(2 if all_done else 15)


if __name__ == "__main__":
    main()
