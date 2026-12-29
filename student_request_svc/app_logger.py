"""Central logging for the student request service."""

import logging
import os

SERVICE_NAME = "student_request_service"

_handler = logging.StreamHandler()
_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))


def get_logger(name=None):
    return logging.getLogger(f"{SERVICE_NAME}.{name}" if name else SERVICE_NAME)


def init_logging(app):
    level = str(app.config.get("LOG_LEVEL") or os.getenv("LOG_LEVEL") or "INFO").upper()

    # app.logger reports unhandled request errors, so it shares the same output.
    for logger in (get_logger(), app.logger):
        logger.handlers = [_handler]
        logger.setLevel(level)
        logger.propagate = False
