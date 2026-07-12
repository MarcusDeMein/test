from sqlalchemy import func, select

from app import models
from tests.conftest import auth_headers, create_approval_request


def _decide(client, request_id, action, json_body=None, user_id="usr_rev1", key=None):
    headers = auth_headers(user_id=user_id)
    if key:
        headers["Idempotency-Key"] = key
    return client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{request_id}/{action}",
        json=json_body,
        headers=headers,
    )


def test_approve_flow(client):
    created = create_approval_request(client)
    response = _decide(client, created["id"], "approve", {"comment": "Approved"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "approved"
    assert body["decidedBy"] == "usr_rev1"
    assert body["decidedAt"]
    assert body["decisionComment"] == "Approved"


def test_reject_flow(client):
    created = create_approval_request(client)
    response = _decide(
        client, created["id"], "reject", {"reason": "Brand tone is wrong"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "rejected"
    assert body["decisionReason"] == "Brand tone is wrong"


def test_reject_requires_reason(client):
    created = create_approval_request(client)
    response = _decide(client, created["id"], "reject", {})
    assert response.status_code == 422


def test_cancel_flow(client):
    created = create_approval_request(client)
    response = _decide(
        client, created["id"], "cancel", {"reason": "Draft was removed"},
        user_id="usr_author",
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["decisionReason"] == "Draft was removed"


def test_cancel_without_body(client):
    created = create_approval_request(client)
    response = _decide(client, created["id"], "cancel", None, user_id="usr_author")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_final_state_cannot_change(client):
    created = create_approval_request(client)
    assert _decide(client, created["id"], "approve", {}).status_code == 200

    reject = _decide(client, created["id"], "reject", {"reason": "changed my mind"})
    assert reject.status_code == 409
    assert reject.json()["error"]["code"] == "invalid_state"

    cancel = _decide(client, created["id"], "cancel", {"reason": "too late"})
    assert cancel.status_code == 409

    approve_again = _decide(client, created["id"], "approve", {})
    assert approve_again.status_code == 409


def test_only_assigned_reviewer_can_decide(client):
    created = create_approval_request(client)
    response = _decide(client, created["id"], "approve", {}, user_id="usr_stranger")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "not_a_reviewer"


def test_cancel_does_not_require_reviewer_membership(client):
    created = create_approval_request(client)
    response = _decide(
        client, created["id"], "cancel", {"reason": "x"}, user_id="usr_author"
    )
    assert response.status_code == 200


def test_decision_replay_with_idempotency_key(client, db_session):
    created = create_approval_request(client)
    first = _decide(
        client, created["id"], "approve", {"comment": "ok"}, key="approve-key"
    )
    second = _decide(
        client, created["id"], "approve", {"comment": "ok"}, key="approve-key"
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()

    audit_count = db_session.scalar(
        select(func.count())
        .select_from(models.AuditLog)
        .where(models.AuditLog.action == "approved")
    )
    assert audit_count == 1


def test_decide_missing_request_returns_404(client):
    response = _decide(client, "nonexistent-id", "approve", {})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
