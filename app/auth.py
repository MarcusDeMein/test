"""Auth stub for local runs.

The caller identifies itself with three headers:

    X-User-Id:      usr_1
    X-Workspace-Id: ws_1
    X-Actions:      approval:read,approval:create

A real deployment would replace this with token verification (JWT / gateway
introspection) that yields the same AuthContext.
"""

from dataclasses import dataclass
from typing import Callable, Optional

from fastapi import Depends, Header, Path

from app.errors import AppError

KNOWN_ACTIONS = frozenset(
    {"approval:read", "approval:create", "approval:decide", "approval:cancel"}
)


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    workspace_id: str
    actions: frozenset[str]


def get_auth_context(
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
    x_workspace_id: Optional[str] = Header(default=None, alias="X-Workspace-Id"),
    x_actions: Optional[str] = Header(default=None, alias="X-Actions"),
) -> AuthContext:
    if not x_user_id or not x_user_id.strip():
        raise AppError(401, "unauthorized", "X-User-Id header is required")
    if not x_workspace_id or not x_workspace_id.strip():
        raise AppError(401, "unauthorized", "X-Workspace-Id header is required")
    if not x_actions or not x_actions.strip():
        raise AppError(401, "unauthorized", "X-Actions header is required")

    actions = frozenset(a.strip() for a in x_actions.split(",") if a.strip())
    if not actions:
        raise AppError(401, "unauthorized", "X-Actions header must list actions")

    return AuthContext(
        user_id=x_user_id.strip(),
        workspace_id=x_workspace_id.strip(),
        actions=actions,
    )


def require_action(action: str) -> Callable[..., AuthContext]:
    """Dependency: caller must belong to the path workspace and hold `action`."""

    def dependency(
        workspace_id: str = Path(...),
        auth: AuthContext = Depends(get_auth_context),
    ) -> AuthContext:
        if auth.workspace_id != workspace_id:
            raise AppError(
                403,
                "workspace_forbidden",
                "Credentials do not grant access to this workspace",
            )
        if action not in auth.actions:
            raise AppError(403, "missing_action", f"Action '{action}' is required")
        return auth

    return dependency
