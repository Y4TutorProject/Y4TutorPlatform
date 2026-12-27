import os
from datetime import timedelta
from functools import partial

from flask import Flask, jsonify
from flask_wtf.csrf import CSRFError, CSRFProtect
from pymongo.errors import PyMongoError

from notification_svc.notification_service import NotificationService
from notification_svc.notifications_dao.mongo_notification_dao import (
    MongoNotificationDAO,
)
from notification_svc.users_client import UserLookupError, lookup_notification_email


def create_app(config=None, dao=None):
    """Create the notification application and initialize its data layer.

    Args:
        config (dict | None): Flask configuration overrides.
        dao (NotificationStore | None): Notification data-access object.

    Returns:
        Flask: Configured notification application.

    Raises:
        RuntimeError: No sufficiently long application secret is configured.
        PyMongoError: MongoDB cannot be reached or initialized.
    """
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.getenv("NOTIFICATIONS_KEY"),
        DASHBOARD_SHARED_SECRET=os.getenv("DASHBOARD_SHARED_SECRET"),
        USERS_API_URL=os.getenv("USERS_API_URL", "http://users_svc:5000"),
        NOTIFICATION_USER_LOOKUP_TOKEN=os.getenv("NOTIFICATION_USER_LOOKUP_TOKEN", ""),
        PUBLIC_BASE_URL=os.getenv("PUBLIC_BASE_URL", "http://localhost:8080"),
        SESSION_COOKIE_NAME="notification_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "true").lower() == "true",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=1),
        SESSION_REFRESH_EACH_REQUEST=False,
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    if config:
        app.config.update(config)

    secret_key = app.config.get("SECRET_KEY") 
    if not isinstance(secret_key, str) or len(secret_key) < 32:
        raise RuntimeError(
            "Set SECRET_KEY (or NOTIFICATIONS_KEY) to a random secret of at least 32 characters."
        )
    app.config["SECRET_KEY"] = secret_key

    if dao is None:
        dao = MongoNotificationDAO()
    dao.connect_to_database()
    dao.ensure_indexes()
    app.extensions["notification_dao"] = dao
    app.extensions["notification_service"] = NotificationService(
        dao,
        email_lookup=partial(
            lookup_notification_email,
            app.config["USERS_API_URL"],
            app.config["NOTIFICATION_USER_LOOKUP_TOKEN"],
        ),
        public_base_url=app.config["PUBLIC_BASE_URL"],
    )

    csrf = CSRFProtect(app)
    from .app import notifications
    csrf.exempt(notifications)

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        """Return a generic response when CSRF validation fails."""
        return jsonify(error="Missing, invalid, or expired CSRF token."), 400

    @app.errorhandler(PyMongoError)
    def database_error(error):
        """Log database failures and return a generic retryable response."""
        app.logger.error(
            "Notification database operation failed (%s).", type(error).__name__
        )
        return jsonify(error="Notification service temporarily unavailable."), 503

    @app.errorhandler(UserLookupError)
    def user_lookup_error(error):
        app.logger.warning("Notification recipient lookup failed (%s).", type(error).__name__)
        return jsonify(error="Notification recipient lookup unavailable."), 503

    @app.after_request
    def security_headers(response):
        """Prevent caching and MIME-type sniffing."""
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    app.register_blueprint(notifications)
    return app
