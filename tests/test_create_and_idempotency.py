from sqlalchemy import func, select

from app import models
from tests.conftest import auth_headers, create_request_payload


def _post_create(client, headers_extra=None, **payload_overrides):
    headers = {**auth_headers(user_id="usr_author"), **(headers_extra or {})}
    return client.post(
        "/api/v1/workspaces/ws_1/approval-requests",
        json=create_request_payload(**payload_overrides),
        headers=headers,
    )


def test_create_approval_request(client):
    response = _post_create(client, {"Idempotency-Key": "key-create-1"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["id"]
    assert body["workspaceId"] == "ws_1"
    assert body["sourceType"] == "publication"
    assert body["sourceId"] == "pub_123"
    assert body["title"] == "Instagram reel draft"
    assert body["reviewerUserIds"] == ["usr_rev1", "usr_rev2"]
    assert body["status"] == "pending"
    assert body["createdBy"] == "usr_author"
    assert body["decidedBy"] is None
    assert body["createdAt"]


def test_create_requires_idempotency_key(client):
    response = _post_create(client)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "missing_idempotency_key"


def test_create_replay_returns_same_request_without_duplicate(client, db_session):
    first = _post_create(client, {"Idempotency-Key": "key-replay"})
    second = _post_create(client, {"Idempotency-Key": "key-replay"})

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json() == second.json()

    count = db_session.scalar(
        select(func.count()).select_from(models.ApprovalRequest)
    )
    assert count == 1


def test_same_key_with_different_body_conflicts(client):
    first = _post_create(client, {"Idempotency-Key": "key-conflict"})
    assert first.status_code == 201

    second = _post_create(
        client, {"Idempotency-Key": "key-conflict"}, title="Another title"
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "idempotency_conflict"


def test_invalid_source_type_rejected(client):
    response = _post_create(
        client, {"Idempotency-Key": "key-bad-type"}, sourceType="video"
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_validation_errors_do_not_echo_input(client):
    response = _post_create(
        client,
        {"Idempotency-Key": "key-no-echo"},
        sourceType="token=secret_value_123",
    )
    assert response.status_code == 422
    assert "secret_value_123" not in response.text


def test_empty_reviewers_rejected(client):
    response = _post_create(
        client, {"Idempotency-Key": "key-no-reviewers"}, reviewerUserIds=[]
    )
    assert response.status_code == 422


def test_duplicate_reviewers_are_deduplicated(client):
    response = _post_create(
        client,
        {"Idempotency-Key": "key-dupes"},
        reviewerUserIds=["usr_rev1", "usr_rev1", "usr_rev2"],
    )
    assert response.status_code == 201
    assert response.json()["reviewerUserIds"] == ["usr_rev1", "usr_rev2"]
