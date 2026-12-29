from . import account, auth, dashboard, help_tickets, messaging, payouts, platform, pwa, sessions, student, tutor_requests


def register_routes(app):
    """Register every dashboard blueprint on the app."""
    for module in (auth, account, dashboard, student, messaging, sessions, payouts, platform, help_tickets, pwa, tutor_requests ):
        app.register_blueprint(module.bp)
