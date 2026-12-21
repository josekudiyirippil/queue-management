"""Exercise the HTTP boundary with fake responses only."""

import json
from unittest.mock import Mock, patch

import pytest
import requests

TRACE = "a" * 32
NOTIFICATION = "12345678-1234-1234-1234-123456789012"


@pytest.fixture
def audit(app):
    from api.services.notify_trace import LOGGER

    app.config.update(
        EMAIL_PROVIDER="NOTIFY",
        SMS_PROVIDER="NOTIFY",
        NOTIFY_API_KEY="private-key",
        NOTIFY_API_BASE_URL="https://example.invalid",
        NOTIFY_EMAIL_TEMPLATE_ID="email",
        NOTIFY_SMS_TEMPLATE_ID="sms",
    )
    records = []
    with patch.object(LOGGER, "log", side_effect=lambda level, record: records.append(json.loads(record))):
        yield records
    log = json.dumps(records)
    for private in ("private-key", "private@example.com", "private-message", "5550100", "private-header"):
        assert private not in log


def reply(status, data):
    return Mock(status_code=status, headers={"X-Request-ID": "private-header"}, json=Mock(return_value=data))


def test_email_rejection_does_not_hide_later_acceptance(client, audit):
    with patch(
        "api.services.notify_client.requests.post",
        side_effect=[
            reply(400, {"message": "private@example.com", "upstream": {"request_id": "b" * 32}}),
            reply(201, {"id": NOTIFICATION, "content": {"body": "private-message"}}),
        ],
    ) as post:
        response = client.post(
            "/api/v1/notifications/email",
            headers={"X-Notification-Trace": TRACE},
            json={
                "to": ["private@example.com", "second@example.com"],
                "subject": "private-message",
                "body": "private-message",
            },
        )
    assert response.status_code == 200 and response.json == {}
    assert post.call_count == 2
    assert {e["trace_id"] for e in audit} == {TRACE}
    assert {e["request_id"] for e in audit} == {response.headers["X-Notification-Request-ID"]}
    results = [e for e in audit if e["event"] == "recipient_result"]
    assert [e["outcome"] for e in results] == ["rejected", "accepted"]
    assert results[0]["upstream_id"] == "b" * 32
    assert results[0]["provider_status"] == 400
    assert results[1]["notification_id"] == NOTIFICATION
    assert results[0]["attempt_id"] != results[1]["attempt_id"]


def test_sms_skips_invalid_content_unknown_outcome_and_success(client, audit):
    item = {"user_telephone": "+16045550100", "type": "CUSTOM", "message": "private-message"}
    with patch(
        "api.services.notify_client.requests.post",
        side_effect=[
            requests.ReadTimeout("private-message"),
            reply(201, {"id": NOTIFICATION}),
        ],
    ) as post:
        response = client.post("/api/v1/notifications/sms", json=[{}, {**item, "message": ""}, item, item])
    assert response.status_code == 200 and post.call_count == 2
    results = [e for e in audit if e["event"] == "recipient_result"]
    assert [e["outcome"] for e in results] == ["skipped", "failed", "unknown", "accepted"]
    (summary,) = [e for e in audit if e["event"] == "batch_finished"]
    assert summary["total"] == 4 and summary["attempted"] == 2
    assert [summary[key] for key in ("accepted", "rejected", "failed", "skipped", "unknown")] == [1, 0, 1, 1, 1]


@pytest.mark.parametrize("status", [201, 500])
def test_ambiguous_result_is_not_retried(status, client, audit):
    with patch("api.services.notify_client.requests.post", return_value=reply(status, {})) as post:
        client.post("/api/v1/notifications/email", json={"to": "private@example.com"})
    post.assert_called_once()
    (result,) = [e for e in audit if e["event"] == "recipient_result"]
    assert result["outcome"] == "unknown" and result["provider_status"] == status


def test_bad_json_still_traced_before_dispatch(client, audit):
    response = client.post("/api/v1/notifications/sms", data="{", headers={"X-Notification-Trace": "private-header"})
    assert response.status_code == 400
    assert [e["event"] for e in audit] == ["request_received", "request_finished"]
    assert audit[0]["trace_id"] == response.headers["X-Notification-Request-ID"]
