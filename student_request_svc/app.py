
import os

from flask import Flask
from pymongo.errors import PyMongoError

from .app_logger import get_logger, init_logging
from .proposals_routes import bp as proposals_bp
from .requests_routes import bp as requests_bp
from .request_proposal_service import RequestProposalService
from .request_proposal_dao.ProposalsDAO import MongoProposalsDAO 
from .request_proposal_dao.RequestsDAO import MongoRequestsDAO
from .session_management import bp as session_bp


def create_app(config=None, requests_dao=None, proposals_dao=None):
    app = Flask(__name__)
    app.config["DASHBOARD_SHARED_SECRET"] = os.getenv("DASHBOARD_SHARED_SECRET")
    app.config["SESSION_API_URL"] = os.getenv("SESSION_API_URL")
    app.config["STUDENT_REQUESTS_SHARED_SECRET"] = os.getenv("STUDENT_REQUESTS_SHARED_SECRET")
    if config:
        app.config.update(config)
    request_proposal_service_config = app.config.copy()

    init_logging(app)
    logger = get_logger()
    try:
        if requests_dao is None:
            requests_dao = MongoRequestsDAO(
                uri=app.config.get("MONGO_URI"),
                db_name=app.config.get("MONGO_DB_NAME"),
            )
        if proposals_dao is None:
            proposals_dao = MongoProposalsDAO(
                uri=app.config.get("MONGO_URI"),
                db_name=app.config.get("MONGO_DB_NAME"),
                client=requests_dao.client,
            )
        requests_dao.connect_to_database()
        proposals_dao.connect_to_database()
        requests_dao.ensure_indexes()
        proposals_dao.ensure_indexes()
    except (KeyError, PyMongoError):
        logger.exception("Failed to initialize the student request database")
        raise

    app.extensions["requests_dao"] = requests_dao
    app.extensions["proposals_dao"] = proposals_dao
    app.config["request_proposal_service"] = RequestProposalService(
        requests_dao, proposals_dao
    )
    app.config["request_proposal_service"].config = request_proposal_service_config
    app.register_blueprint(requests_bp)
    app.register_blueprint(proposals_bp)
    app.register_blueprint(session_bp)

    logger.info("Student request service started")
    return app