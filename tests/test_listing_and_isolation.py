from tests.conftest import auth_headers, create_approval_request


def test_list_returns_workspace_requests(client):
    create_approval_request(client, title="First")
    create_approval_request(client, title="Second")

    response = client.get(
        "/api/v1/workspaces/ws_1/approval-requests",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert len(body["items"]) == 2
    titles = {item["title"] for item in body["items"]}
    assert titles == {"First", "Second"}


def test_workspace_isolation_in_list(client):
    create_approval_request(client, workspace_id="ws_1")
    create_approval_request(client, workspace_id="ws_2")

    response = client.get(
        "/api/v1/workspaces/ws_2/approval-requests",
        headers=auth_headers(workspace_id="ws_2"),
    )
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["workspaceId"] == "ws_2"


def test_workspace_isolation_in_get(client):
    created = create_approval_request(client, workspace_id="ws_1")

    response = client.get(
        f"/api/v1/workspaces/ws_2/approval-requests/{created['id']}",
        headers=auth_headers(workspace_id="ws_2"),
    )
    assert response.status_code == 404


def test_get_single_request(client):
    created = create_approval_request(client)
    response = client.get(
        f"/api/v1/workspaces/ws_1/approval-requests/{created['id']}",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["id"] == created["id"]


def test_get_unknown_request_returns_404(client):
    response = client.get(
        "/api/v1/workspaces/ws_1/approval-requests/unknown",
        headers=auth_headers(),
    )
    assert response.status_code == 404


def test_list_filter_by_status(client):
    created = create_approval_request(client)
    create_approval_request(client)
    client.post(
        f"/api/v1/workspaces/ws_1/approval-requests/{created['id']}/approve",
        json={},
        headers=auth_headers(user_id="usr_rev1"),
    )

    response = client.get(
        "/api/v1/workspaces/ws_1/approval-requests?status=approved",
        headers=auth_headers(),
    )
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["status"] == "approved"


def test_list_filter_by_source_type(client):
    create_approval_request(client, sourceType="publication")
    create_approval_request(client, sourceType="scenario", sourceId="scn_1")

    response = client.get(
        "/api/v1/workspaces/ws_1/approval-requests?sourceType=scenario",
        headers=auth_headers(),
    )
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["sourceType"] == "scenario"


def test_list_pagination(client):
    for i in range(3):
        create_approval_request(client, title=f"Request {i}")

    response = client.get(
        "/api/v1/workspaces/ws_1/approval-requests?limit=2&offset=0",
        headers=auth_headers(),
    )
    body = response.json()
    assert body["total"] == 3
    assert len(body["items"]) == 2
    assert body["limit"] == 2
    assert body["offset"] == 0

    response = client.get(
        "/api/v1/workspaces/ws_1/approval-requests?limit=2&offset=2",
        headers=auth_headers(),
    )
    body = response.json()
    assert body["total"] == 3
    assert len(body["items"]) == 1
