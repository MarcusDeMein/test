from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import service
from app.auth import AuthContext, require_action
from app.db import get_db
from app.errors import AppError
from app.schemas import (
    ApprovalRequestCreate,
    ApprovalRequestListOut,
    ApprovalRequestOut,
    ApproveBody,
    CancelBody,
    RejectBody,
    RequestStatus,
    SourceType,
)

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/approval-requests",
    tags=["approval-requests"],
)


def _idempotency_key_header(
    idempotency_key: Optional[str] = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=255,
        description="Client-generated key that makes the POST retry-safe",
    ),
) -> Optional[str]:
    if idempotency_key is not None and not idempotency_key.strip():
        return None
    return idempotency_key


@router.post("", response_model=ApprovalRequestOut, status_code=201)
def create_approval_request(
    workspace_id: str,
    payload: ApprovalRequestCreate,
    auth: AuthContext = Depends(require_action("approval:create")),
    db: Session = Depends(get_db),
    idempotency_key: Optional[str] = Depends(_idempotency_key_header),
):
    if idempotency_key is None:
        raise AppError(
            400,
            "missing_idempotency_key",
            "Idempotency-Key header is required for this endpoint",
        )
    body, status_code, _ = service.create_approval_request(
        db,
        auth=auth,
        workspace_id=workspace_id,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    return JSONResponse(status_code=status_code, content=body)


@router.get("", response_model=ApprovalRequestListOut)
def list_approval_requests(
    workspace_id: str,
    auth: AuthContext = Depends(require_action("approval:read")),
    db: Session = Depends(get_db),
    status: Optional[RequestStatus] = Query(default=None),
    source_type: Optional[SourceType] = Query(default=None, alias="sourceType"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    items, total = service.list_approval_requests(
        db,
        workspace_id,
        status=status,
        source_type=source_type,
        limit=limit,
        offset=offset,
    )
    return ApprovalRequestListOut(
        items=[ApprovalRequestOut.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{request_id}", response_model=ApprovalRequestOut)
def get_approval_request(
    workspace_id: str,
    request_id: str,
    auth: AuthContext = Depends(require_action("approval:read")),
    db: Session = Depends(get_db),
):
    return service.get_approval_request(db, workspace_id, request_id)


@router.post("/{request_id}/approve", response_model=ApprovalRequestOut)
def approve_approval_request(
    workspace_id: str,
    request_id: str,
    payload: Optional[ApproveBody] = None,
    auth: AuthContext = Depends(require_action("approval:decide")),
    db: Session = Depends(get_db),
    idempotency_key: Optional[str] = Depends(_idempotency_key_header),
):
    body = payload or ApproveBody()
    response_body, status_code, _ = service.decide(
        db,
        auth=auth,
        workspace_id=workspace_id,
        request_id=request_id,
        decision="approve",
        note=body.comment,
        idempotency_key=idempotency_key,
    )
    return JSONResponse(status_code=status_code, content=response_body)


@router.post("/{request_id}/reject", response_model=ApprovalRequestOut)
def reject_approval_request(
    workspace_id: str,
    request_id: str,
    payload: RejectBody,
    auth: AuthContext = Depends(require_action("approval:decide")),
    db: Session = Depends(get_db),
    idempotency_key: Optional[str] = Depends(_idempotency_key_header),
):
    response_body, status_code, _ = service.decide(
        db,
        auth=auth,
        workspace_id=workspace_id,
        request_id=request_id,
        decision="reject",
        note=payload.reason,
        idempotency_key=idempotency_key,
    )
    return JSONResponse(status_code=status_code, content=response_body)


@router.post("/{request_id}/cancel", response_model=ApprovalRequestOut)
def cancel_approval_request(
    workspace_id: str,
    request_id: str,
    payload: Optional[CancelBody] = None,
    auth: AuthContext = Depends(require_action("approval:cancel")),
    db: Session = Depends(get_db),
    idempotency_key: Optional[str] = Depends(_idempotency_key_header),
):
    body = payload or CancelBody()
    response_body, status_code, _ = service.decide(
        db,
        auth=auth,
        workspace_id=workspace_id,
        request_id=request_id,
        decision="cancel",
        note=body.reason,
        idempotency_key=idempotency_key,
    )
    return JSONResponse(status_code=status_code, content=response_body)
