
import os
import smtplib
from email.message import EmailMessage

def send_email_notification(recipient_email, subject, body):
        message = EmailMessage()
        message["From"] = os.getenv("MAIL_FROM", "noreply@y4tutorplatform.local")
        message["To"] = recipient_email
        message["Subject"] = subject
        message.set_content(body)

        with smtplib.SMTP(
            os.getenv("SMTP_HOST", "mailpit"),
            int(os.getenv("SMTP_PORT", "1025")),
            timeout=10,
        ) as smtp:
            smtp.send_message(message)