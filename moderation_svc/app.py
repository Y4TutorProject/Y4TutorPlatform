from flask import Flask, jsonify


def create_app(config=None, dao=None):
    """Create the moderation API. Reports and tickets are added in YGPT-98, YGPT-102 and YGPT-78."""
    app = Flask(__name__)
    if config:
        app.config.update(config)

    # Tests pass in a dao backed by mongomock; otherwise connect to the real database.
    if dao is None:
        from moderation_svc.moderation_dao.MongoModerationDAO import MongoModerationDAO
        dao = MongoModerationDAO()
        dao.connect_to_database()
        dao.setup_database()
    app.extensions["moderation_dao"] = dao

    @app.route('/health', methods=['GET'])
    def health():
        return jsonify({'status': 'healthy'}), 200

    return app
