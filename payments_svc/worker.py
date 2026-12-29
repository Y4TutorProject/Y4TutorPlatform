"""Run as python -m payments_svc.worker. Books paid sessions, makes refunds and pays tutors, trying again if one fails.

Each step that changes what someone is paid saves a notification first, and send_notifications
sends them. A step repeated after a restart saves the same key, so nobody is told twice.
"""
import logging
import signal
from datetime import datetime, timedelta, timezone
from threading import Event

from payments_svc.app import create_app
from payments_svc.moderation_client import ModerationClient, ModerationUnavailable
from payments_svc.notifications_client import NotificationsClient, NotificationsUnavailable, euro, session_when
from payments_svc.payouts import start_monthly_payouts
from payments_svc.providers.PaymentProvider import PayoutRefused, ProviderError
from payments_svc.refund_watch import WINDOW, alerts_due, refund_events
from payments_svc.sessions_client import SessionsClient, SessionsUnavailable

logger = logging.getLogger("payments_worker")


def notify(dao, key, kind, payment, amount, now):
    """Save a notification about money for the payment's tutor or student."""
    role = "student" if kind == "refund_issued" else "tutor"
    dao.queue_notification(key, kind, payment[f"{role}Id"], role,
                           {"amount": euro(amount), **session_when(payment.get("startTime"))}, now)


def book_paid_sessions(dao, sessions, now=None):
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
            notify(dao, f"paid:{payment['sessionId']}", "payment_received", payment, payment["amount"],
                   now or datetime.now(timezone.utc))
            dao.session_confirmed(payment["sessionId"])
        else:
            dao.start_refund(payment["sessionId"], ["confirming"], "not_booked")
    return all_done


def apply_reprices(dao, sessions):
    """Move each session paid for at a higher price, or refund the new payment if it can no longer move."""
    all_done = True
    for reprice in dao.list_by_status("reprice_paid"):
        main = next(iter(dao.get_payments([reprice["repriceFor"]])), None)
        try:
            moved = bool(main) and main["status"] == "held" and sessions.reschedule_paid(
                reprice["repriceFor"], reprice["repriceAt"], reprice["amount"])
        except SessionsUnavailable as error:
            logger.warning("Could not move session %s to its new time (%s)", reprice["repriceFor"], error)
            all_done = False
            continue
        if moved:
            dao.merge_reprice(reprice)
        else:
            dao.start_refund(reprice["sessionId"], ["reprice_paid"], "reschedule_not_applied")
    return all_done


def make_refunds(dao, provider, now):
    all_done = True
    dao.end_refund_reviews(now)
    for payment in dao.list_price_refunds():
        try:
            provider.refund(payment["providerPaymentId"], payment["priceRefundPending"])
        except ProviderError as error:
            logger.warning("Could not refund a lower price for session %s (%s)", payment["sessionId"], error)
            all_done = False
            continue
        notify(dao, f"refund:{payment['sessionId']}:price:{payment.get('priceRefunded', 0)}", "refund_issued",
               payment, payment["priceRefundPending"], now)
        dao.price_refund_made(payment["sessionId"], payment["priceRefundPending"])
    for payment in dao.list_by_status("refund_pending"):
        try:
            provider.refund(payment["providerPaymentId"])
        except ProviderError as error:
            logger.warning("Could not refund session %s (%s)", payment["sessionId"], error)
            all_done = False
            continue
        notify(dao, f"refund:{payment['sessionId']}", "refund_issued", payment, payment["amount"], now)
        dao.refund_made(payment["sessionId"], now)
    for payment in dao.list_by_status("partial_refund_pending"):
        try:
            provider.refund(payment["providerPaymentId"], payment["refundAmount"])
        except ProviderError as error:
            logger.warning("Could not make a partial refund for session %s (%s)", payment["sessionId"], error)
            all_done = False
            continue
        notify(dao, f"refund:{payment['sessionId']}", "refund_issued", payment, payment["refundAmount"], now)
        dao.partial_refund_made(payment["sessionId"], now)
    for payment in dao.list_by_status("fee_refund_pending"):
        refund = payment["amount"] - payment["cancellationFee"]["total"]
        try:
            if refund > 0:
                provider.refund(payment["providerPaymentId"], refund)
        except ProviderError as error:
            logger.warning("Could not refund session %s less its cancellation fee (%s)", payment["sessionId"], error)
            all_done = False
            continue
        if refund > 0:
            notify(dao, f"refund:{payment['sessionId']}", "refund_issued", payment, refund, now)
        dao.fee_refund_made(payment["sessionId"], max(refund, 0), now)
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
        dao.queue_notification(f"payout:{payout['id']}", "payout_sent", payout["tutorId"], "tutor",
                               {"amount": euro(payout["amount"])}, now)
        dao.payout_sent(payout, transfer_id, now)
    return all_done


def send_notifications(dao, notifications, now):
    """Send saved notifications through the dashboard, oldest first. If it is down, the rest wait for the
    next round. If it isn't set up, they are dropped, so none pile up to be sent later."""
    for note in dao.list_pending_notifications(now):
        if not notifications.configured:
            dao.notification_done(note["key"], "not_sent")
            continue
        try:
            sent = notifications.send(note["key"], note["kind"], note["recipientId"], note["role"], note["payload"],
                                      retry=note.get("attempts", 0) > 0)
        except NotificationsUnavailable as error:
            dao.notification_failed(note["key"])
            logger.warning("Could not send notification %s (%s)", note["key"], error)
            return False
        if not sent:
            logger.warning("notification_svc refused notification %s", note["key"])
        dao.notification_done(note["key"], "sent" if sent else "refused")
    return True


def main():
    logging.basicConfig(level=logging.INFO)
    stopping = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    app = create_app()
    dao, provider = app.extensions["payments_dao"], app.extensions["payment_provider"]
    sessions = SessionsClient(app.config["SESSIONS_API_URL"], app.config["EVENTS_SHARED_SECRET"])
    moderation = ModerationClient(app.config["MODERATION_API_URL"], app.config["MODERATION_SHARED_SECRET"])
    notifications = NotificationsClient(app.config["DASHBOARD_API_URL"], app.config["NOTIFICATIONS_SHARED_SECRET"])
    while not stopping.is_set():
        all_done = False
        try:
            now = datetime.now(timezone.utc)
            closed = close_unanswered_complaints(dao, moderation, now)
            booked = book_paid_sessions(dao, sessions, now) & apply_reprices(dao, sessions)
            refunded = make_refunds(dao, provider, now)
            watched = watch_refunds(dao, moderation, now)
            dao.end_dispute_periods(now)
            fees_saved = save_card_fees(dao, provider)
            started = start_monthly_payouts(dao, provider, now)
            paid = send_payouts(dao, provider, now)
            notified = send_notifications(dao, notifications, now)
            all_done = paid and notified and booked and refunded and fees_saved and started and closed and watched
        except Exception as error:
            logger.error("Payments worker could not finish (%s).", type(error).__name__)
        stopping.wait(2 if all_done else 15)


if __name__ == "__main__":
    main()
