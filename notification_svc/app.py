
from flask import Blueprint, request
import requests
from .Models.NotificationBody import build_notification_content

notifications = Blueprint("notifications", __name__)


@notifications.get("/health")
def health_check():
    """Health check endpoint for the notification service."""
    return {"status": "ok"}, 200

# @notifications.get("/view_notification_body")
# def view_notification_body():
#     type, payload = request.get_json().get("type"), request.get_json().get("payload")

#     title, message = build_notification_content(
#         type, payload
#     )
#     return {"title": title, "message": message}, 200



@notifications.post("/new_message")
def new_message():
    """
    trigger a new message notification
    """
    user_id = request.get_json()