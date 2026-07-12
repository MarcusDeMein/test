import os

os.environ.setdefault("APP_DATABASE_URL", "sqlite://")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app

ALL_ACTIONS = "approval:read,approval:create,approval:decide,approval:cancel"


@pytest.fixture()
def engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def db_session(session_factory):
    session = session_factory()
    yield session
    session.close()


@pytest.fixture()
def client(session_factory):
    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def auth_headers(
    workspace_id: str = "ws_1",
    user_id: str = "usr_rev1",
    actions: str = ALL_ACTIONS,
) -> dict:
    return {
        "X-User-Id": user_id,
        "X-Workspace-Id": workspace_id,
        "X-Actions": actions,
    }


def create_request_payload(**overrides) -> dict:
    payload = {
        "sourceType": "publication",
        "sourceId": "pub_123",
        "title": "Instagram reel draft",
        "description": "Needs final approval",
        "reviewerUserIds": ["usr_rev1", "usr_rev2"],
    }
    payload.update(overrides)
    return payload


def create_approval_request(client, workspace_id="ws_1", user_id="usr_author", **overrides):
    idempotency_key = overrides.pop("idempotency_key", None) or os.urandom(8).hex()
    response = client.post(
        f"/api/v1/workspaces/{workspace_id}/approval-requests",
        json=create_request_payload(**overrides),
        headers={
            **auth_headers(workspace_id=workspace_id, user_id=user_id),
            "Idempotency-Key": idempotency_key,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()
