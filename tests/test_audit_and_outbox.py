from sqlalchemy import select

from app import models
from tests.conftest import auth_headers, create_approval_request


def test_create_writes_audit_and_outbox(client, db_session):
    created = create_approval_request(client)

    audit = db_session.scalars(
        select(models.AuditLog).where(models.AuditLog.request_id == created["id"])
    ).all()
    assert len(audit) == 1
    assert audit[0].action == "created"
    assert audit[0].actor_user_id == "usr_author"
    assert audit[0].workspace_id == "ws_1"

    events = db_session.scalars(
        select(models.OutboxEvent).where(
            models.OutboxEvent.event_type == "approval_request.created"
        )
    ).all()
    assert len(events) == 1
    assert events[0].published_at is None


def test_decision_writes_audit_and_outbox(client, db_session):
    created = create_approval_request(client)
    response = client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{created['id']}/reject",
        json={"reason": "Brand tone is wrong"},
        headers=auth_headers(user_id="usr_rev2"),
    )
    assert response.status_code == 200

    audit = db_session.scalars(
        select(models.AuditLog).where(
            models.AuditLog.request_id == created["id"],
            models.AuditLog.action == "rejected",
        )
    ).all()
    assert len(audit) == 1
    assert audit[0].actor_user_id == "usr_rev2"
    assert audit[0].details == {"reason": "Brand tone is wrong"}

    events = db_session.scalars(
        select(models.OutboxEvent).where(
            models.OutboxEvent.event_type == "approval_request.rejected"
        )
    ).all()
    assert len(events) == 1


def test_event_payload_contains_only_whitelisted_fields(client, db_session):
    created = create_approval_request(
        client,
        title="Secret campaign title",
        description="Contains email john@example.com and token=abc123",
    )

    event = db_session.scalar(
        select(models.OutboxEvent).where(
            models.OutboxEvent.event_type == "approval_request.created"
        )
    )
    payload = event.payload
    assert set(payload.keys()) == {
        "eventId",
        "eventType",
        "occurredAt",
        "workspaceId",
        "actorUserId",
        "data",
    }
    assert set(payload["data"].keys()) == {
        "approvalRequestId",
        "sourceType",
        "sourceId",
        "status",
    }
    serialized = str(payload)
    assert "john@example.com" not in serialized
    assert "token=abc123" not in serialized
    assert "Secret campaign title" not in serialized
    assert payload["data"]["approvalRequestId"] == created["id"]
