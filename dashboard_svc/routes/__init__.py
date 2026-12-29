from . import (account, auth, dashboard, help_tickets, messaging, payouts, platform, pwa, reviews,
               service_notifications, sessions, student)


def register_routes(app):
    """Register every dashboard blueprint on the app."""
    for module in (auth, account, dashboard, student, messaging, sessions, reviews, payouts, platform, help_tickets, pwa):
        app.register_blueprint(module.bp)
    # Other services call this one, signed instead of with a CSRF token.
    app.register_blueprint(service_notifications.bp)
    app.extensions["csrf"].exempt(service_notifications.bp)
