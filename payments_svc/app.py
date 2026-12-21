import hashlib
import hmac
import os

from flask import Flask, jsonify, request

from payments_svc.providers.PaymentProvider import InvalidWebhook

SESSION_STATUSES = {
    "session.booked": "booked",
    "session.completed": "completed",
    "session.cancelled": "cancelled",
}
SESSION_FIELDS = ["id", "tutorId", "studentId", "price"]


def make_provider(config):
    """The payment provider chosen by PAYMENT_PROVIDER."""
    if config["PAYMENT_PROVIDER"] == "stripe":
        from payments_svc.providers.StripeProvider import StripeProvider
        return StripeProvider(config["STRIPE_SECRET_KEY"], config["STRIPE_WEBHOOK_SECRET"])
    raise RuntimeError(f"Unknown payment provider: {config['PAYMENT_PROVIDER']}")


def create_app(config=None, dao=None, provider=None):
    app = Flask(__name__)
    app.config.from_mapping(
        EVENTS_SHARED_SECRET=os.environ.get("EVENTS_SHARED_SECRET"),
        PAYMENT_PROVIDER=os.environ.get("PAYMENT_PROVIDER") or "stripe",
        STRIPE_SECRET_KEY=os.environ.get("STRIPE_SECRET_KEY"),
        STRIPE_WEBHOOK_SECRET=os.environ.get("STRIPE_WEBHOOK_SECRET"),
    )
    if config:
        app.config.update(config)

    if provider is None:
        provider = make_provider(app.config)

    if dao is None:
        from payments_svc.payments_dao.MongoPaymentsDAO import MongoPaymentsDAO
        dao = MongoPaymentsDAO()
        dao.connect_to_database()
        dao.setup_database()

    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({"status": "healthy"}), 200

    def _from_sessions_svc():
        secret = app.config["EVENTS_SHARED_SECRET"]
        signature = request.headers.get("X-Sessions-Signature")
        if not secret or not signature:
            return False
        expected = hmac.new(secret.encode(),
                            request.get_data(cache=True),
                            hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature.encode(), expected.encode())

    @app.route("/events/sessions", methods=["POST"])
    def session_event():
        if not _from_sessions_svc():
            return jsonify({"error": "Unauthorized"}), 401

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Invalid JSON"}), 400
        event, session = data.get("event"), data.get("session")

        if not isinstance(event, str) or event not in SESSION_STATUSES:
            return jsonify({"error": "Unknown event"}), 400
        if not isinstance(session, dict) or any(session.get(field) is None for field in SESSION_FIELDS):
            return jsonify({"error": "Session details are missing"}), 400

        dao.record_sessions(session, SESSION_STATUSES[event])
        return jsonify({"received": True}), 200

    def _handle_payment_event(event):
        # YGPT-92 adds the real handling, such as marking a payment as paid.
        app.logger.info("Received payment event %s", event.type)

    @app.route("/webhooks/<provider_name>", methods=["POST"])
    def payment_webhook(provider_name):
        if provider_name != provider.name:
            return jsonify({"error": "Not found"}), 404
        try:
            event = provider.read_webhook(request.get_data(), request.headers)
        except InvalidWebhook:
            return jsonify({"error": "Invalid webhook"}), 400

        # Marked after handling, so an event that fails is handled when it is sent again.
        if not dao.event_handled(provider.name, event.id):
            _handle_payment_event(event)
            dao.mark_event_handled(provider.name, event.id, event.type)
        return jsonify({"received": True}), 200

    return app
