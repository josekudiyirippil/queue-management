"""Send email through Common Notify."""

from flask import current_app

from ..notify_client import send_batch, send_notification
from ..notify_trace import event
from .email_base_service import EmailBaseService


class EmailNotify(EmailBaseService):
    """Common Notify email provider."""

    def send(self, email_payload):
        recipients = email_payload.get("to") or []
        if isinstance(recipients, str):
            recipients = [recipients]

        if not recipients:
            event("invalid_batch", channel="email", reason="missing_recipients")
            raise ValueError("Email recipient is required")

        def build_payload(recipient):
            return {
                "email_address": recipient,
                "template_id": current_app.config.get("NOTIFY_EMAIL_TEMPLATE_ID", ""),
                "personalisation": {
                    "email_subject": email_payload.get("subject"),
                    "email_text": email_payload.get("body"),
                },
            }

        send_batch("email", recipients, build_payload, send_notification)
