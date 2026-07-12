from tests.conftest import auth_headers, create_request_payload


def test_missing_auth_headers_returns_401(client):
    response = client.get("/api/v1/workspaces/ws_1/approval-requests")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_partial_auth_headers_returns_401(client):
    response = client.get(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers={"X-User-Id": "usr_1", "X-Workspace-Id": "ws_1"},
    )
    assert response.status_code == 401


def test_workspace_mismatch_returns_403(client):
    response = client.get(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers=auth_headers(workspace_id="ws_2"),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "workspace_forbidden"


def test_missing_action_returns_403(client):
    response = client.post(
        "/api/v1/workspaces/ws_1/approval-requests",
        json=create_request_payload(),
        headers={
            **auth_headers(actions="approval:read"),
            "Idempotency-Key": "key-1",
        },
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "missing_action"


def test_cancel_requires_cancel_action(client):
    response = client.post(
        "/api/v1/workspaces/ws_1/approval-requests/some-id/cancel",
        json={"reason": "x"},
        headers=auth_headers(actions="approval:read,approval:create,approval:decide"),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "missing_action"
