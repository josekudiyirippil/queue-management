"""Send SMS through Common Notify."""

from flask import current_app

from ..notify_client import send_batch, send_notification
from .sms_base_service import SmsBaseService


class Notify(SmsBaseService):
    """Common Notify SMS provider."""

    def send(self, sms_payload):
        sms_requests = sms_payload if isinstance(sms_payload, list) else [sms_payload]

        def build_payload(item):
            if not item.get("user_telephone"):
                return None
            return {
                "phone_number": item["user_telephone"],
                "template_id": current_app.config.get("NOTIFY_SMS_TEMPLATE_ID", ""),
                "personalisation": {"sms_text": self._construct_sms_text(item)},
            }

        send_batch("sms", sms_requests, build_payload, send_notification)

    @staticmethod
    def _construct_sms_text(sms_request):
        message_type = sms_request.get("type", "REMINDER")

        if message_type == "CUSTOM":
            text = sms_request.get("message")
        else:
            template_variables = {
                "REMINDER": "SMS_REMINDER_TEMPLATE",
                "CHECKIN_CONFIRMATION": "SMS_CHECKIN_CONFIRMATION_TEMPLATE",
            }
            template_variable = template_variables.get(message_type)
            if not template_variable:
                raise ValueError("Unsupported SMS type: {}".format(message_type))

            template = current_app.config.get(template_variable, "")
            if not template:
                raise RuntimeError("{} is required".format(template_variable))

            values = dict(sms_request)
            values["app_url"] = current_app.config.get("APPOINTMENT_APP_URL", "")
            text = template.format(**values)

        if not text or not text.strip():
            raise ValueError("SMS message is empty")

        return text
