from . import account, auth, dashboard, help_tickets, messaging, payouts, platform, pwa, reviews, sessions, student


def register_routes(app):
    """Register every dashboard blueprint on the app."""
    for module in (auth, account, dashboard, student, messaging, sessions, reviews, payouts, platform, help_tickets, pwa):
        app.register_blueprint(module.bp)
