import os
from pathlib import Path

from flask import Flask, g
from jinja2 import ChoiceLoader, FileSystemLoader

from .routes import register_routes
from .routes.account import can_manage_college, is_platform_admin
from .routes.roles import resolve_active_role, switchable_roles
from .users_client import create_opener


from flask_wtf.csrf import CSRFProtect


def create_app(config=None):
    shared = Path(os.environ.get(
        "FRONTEND_SHARED_PATH",
        Path(__file__).resolve().parent.parent / "frontend_shared",
    ))
    app = Flask(__name__, static_folder=str(shared / "static"), static_url_path="/dashboard/static")
    app.jinja_loader = ChoiceLoader([app.jinja_loader, FileSystemLoader(shared / "templates")])

    app.config["USERS_API_URL"] = os.getenv("USERS_API_URL", "http://gateway/api/users")
    app.config["COLLEGE_API_URL"] = os.getenv("COLLEGE_API_URL", "http://gateway/api/colleges")
    app.config["LMS_API_URL"] = os.getenv("LMS_API_URL", "http://gateway/api/lms")
    app.config["MESSAGING_API_URL"] = os.getenv("MESSAGING_API_URL", "http://gateway/api/messaging")
    app.config["MATCHING_API_URL"] = os.getenv("MATCHING_API_URL", "http://gateway/api/matching")
    app.config["SESSIONS_API_URL"] = os.getenv("SESSIONS_API_URL", "http://gateway/api/sessions")
    app.config["PAYMENTS_API_URL"] = os.getenv("PAYMENTS_API_URL", "http://payments_svc:5000")
    app.config["REVIEWS_API_URL"] = os.getenv("REVIEWS_API_URL", "http://reviews_svc:5000")
    app.config["MODERATION_API_URL"] = os.getenv("MODERATION_API_URL", "http://gateway/api/moderation")
    app.config["DEV_MODE"] = os.getenv("DEV_MODE", "false").lower() == "true"  # shows the test buttons
    app.config["NOTIFICATIONS_API_URL"] = os.getenv("NOTIFICATIONS_API_URL", "http://gateway/api/notifications")
    app.config["STUDENT_REQUEST_API_URL"] = os.getenv("STUDENT_REQUEST_API_URL", "http://gateway/api/tutor_requests") 
    app.config["DASHBOARD_SHARED_SECRET"] = os.getenv("DASHBOARD_SHARED_SECRET")
    # Signs notifications payments_svc and reviews_svc send through the dashboard.
    app.config["NOTIFICATIONS_SHARED_SECRET"] = os.getenv("NOTIFICATIONS_SHARED_SECRET")
    app.config["SECRET_KEY"] = os.getenv("SESSION_SECRET")
    app.config["LOG_LEVEL"] = os.getenv("LOG_LEVEL", "INFO")
    if config:
        app.config.update(config)
    app.logger.setLevel(app.config["LOG_LEVEL"].upper())
    app.extensions["users_opener"] = create_opener()
    app.config["CURRENT_ROLE"] = None
    CSRFProtect(app)


    @app.context_processor
    def inject_roles():
        user = getattr(g, "user", None)
        if not user:
            return {"roles": [], "switchable_roles": [], "active_role": None, "can_switch": False,
                    "is_platform_admin": False, "sees_tickets": False}
        available = switchable_roles(user)

        return {
            "roles": user.get("roles") or [],
            "switchable_roles": available,
            "active_role": resolve_active_role(user),
            "can_switch": len(available) > 1,
            "is_platform_admin": is_platform_admin(user),
            "sees_tickets": is_platform_admin(user) or can_manage_college(user),
        }

    register_routes(app)

    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    return app
