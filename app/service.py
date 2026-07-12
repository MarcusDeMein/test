"""Business logic for approval requests.

Every mutation performs, in a single transaction:
  1. idempotency check / replay (Idempotency-Key);
  2. the state change itself;
  3. an audit log record (who did what);
  4. a transactional-outbox event for future integrations.

Event and audit payloads are built from an explicit whitelist of fields so
secrets / PII can never leak into logs or events.
"""

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.auth import AuthContext
from app.errors import AppError
from app.schemas import (
    ApprovalRequestCreate,
    ApprovalRequestOut,
    RequestStatus,
    SourceType,
)

Decision = Literal["approve", "reject", "cancel"]

_DECISION_TO_STATUS: dict[str, str] = {
    "approve": RequestStatus.approved.value,
    "reject": RequestStatus.rejected.value,
    "cancel": RequestStatus.cancelled.value,
}

_DECISION_TO_EVENT: dict[str, str] = {
    "approve": "approval_request.approved",
    "reject": "approval_request.rejected",
    "cancel": "approval_request.cancelled",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _request_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _find_idempotency_record(
    db: Session, workspace_id: str, key: str
) -> Optional[models.IdempotencyKey]:
    return db.scalar(
        select(models.IdempotencyKey).where(
            models.IdempotencyKey.workspace_id == workspace_id,
            models.IdempotencyKey.key == key,
        )
    )


def _check_idempotency(
    db: Session, workspace_id: str, key: str, endpoint: str, request_hash: str
) -> Optional[models.IdempotencyKey]:
    record = _find_idempotency_record(db, workspace_id, key)
    if record is None:
        return None
    if record.endpoint != endpoint or record.request_hash != request_hash:
        raise AppError(
            409,
            "idempotency_conflict",
            "Idempotency-Key was already used with a different request",
        )
    return record


def _store_idempotency(
    db: Session,
    workspace_id: str,
    key: str,
    endpoint: str,
    request_hash: str,
    response_code: int,
    response_body: dict,
) -> None:
    db.add(
        models.IdempotencyKey(
            workspace_id=workspace_id,
            key=key,
            endpoint=endpoint,
            request_hash=request_hash,
            response_code=response_code,
            response_body=response_body,
            created_at=utcnow(),
        )
    )


def _audit(
    db: Session,
    request: models.ApprovalRequest,
    actor_user_id: str,
    action: str,
    details: Optional[dict],
) -> None:
    db.add(
        models.AuditLog(
            workspace_id=request.workspace_id,
            request_id=request.id,
            actor_user_id=actor_user_id,
            action=action,
            details=details,
            created_at=utcnow(),
        )
    )


def _emit_event(
    db: Session,
    request: models.ApprovalRequest,
    event_type: str,
    actor_user_id: str,
) -> None:
    now = utcnow()
    event_id = str(uuid.uuid4())
    # Whitelisted payload: identifiers and status only, no free-form content.
    payload = {
        "eventId": event_id,
        "eventType": event_type,
        "occurredAt": now.isoformat(),
        "workspaceId": request.workspace_id,
        "actorUserId": actor_user_id,
        "data": {
            "approvalRequestId": request.id,
            "sourceType": request.source_type,
            "sourceId": request.source_id,
            "status": request.status,
        },
    }
    db.add(
        models.OutboxEvent(
            id=event_id,
            workspace_id=request.workspace_id,
            event_type=event_type,
            payload=payload,
            occurred_at=now,
        )
    )


def _serialize(request: models.ApprovalRequest) -> dict:
    return ApprovalRequestOut.model_validate(request).model_dump(
        mode="json", by_alias=True
    )


def _commit_with_idempotency_race_guard(
    db: Session, workspace_id: str, key: Optional[str], endpoint: str, request_hash: str
) -> Optional[tuple[dict, int]]:
    """Commit; on a concurrent duplicate Idempotency-Key, replay the stored response."""
    try:
        db.commit()
        return None
    except IntegrityError:
        db.rollback()
        if key is not None:
            record = _check_idempotency(db, workspace_id, key, endpoint, request_hash)
            if record is not None:
                return record.response_body, record.response_code
        raise


def create_approval_request(
    db: Session,
    *,
    auth: AuthContext,
    workspace_id: str,
    payload: ApprovalRequestCreate,
    idempotency_key: str,
) -> tuple[dict, int, bool]:
    """Returns (response_body, status_code, replayed)."""
    endpoint = f"POST:{workspace_id}:approval-requests:create"
    request_hash = _request_hash(payload.model_dump(mode="json"))

    stored = _check_idempotency(db, workspace_id, idempotency_key, endpoint, request_hash)
    if stored is not None:
        return stored.response_body, stored.response_code, True

    now = utcnow()
    request = models.ApprovalRequest(
        id=str(uuid.uuid4()),
        workspace_id=workspace_id,
        source_type=payload.source_type.value,
        source_id=payload.source_id,
        title=payload.title,
        description=payload.description,
        reviewer_user_ids=payload.reviewer_user_ids,
        status=RequestStatus.pending.value,
        created_by=auth.user_id,
        created_at=now,
        updated_at=now,
    )
    db.add(request)

    _audit(
        db,
        request,
        actor_user_id=auth.user_id,
        action="created",
        details={
            "sourceType": request.source_type,
            "sourceId": request.source_id,
            "reviewerUserIds": request.reviewer_user_ids,
        },
    )
    _emit_event(db, request, "approval_request.created", actor_user_id=auth.user_id)

    body = _serialize(request)
    _store_idempotency(
        db, workspace_id, idempotency_key, endpoint, request_hash, 201, body
    )

    replayed = _commit_with_idempotency_race_guard(
        db, workspace_id, idempotency_key, endpoint, request_hash
    )
    if replayed is not None:
        return replayed[0], replayed[1], True
    return body, 201, False


def get_approval_request(
    db: Session, workspace_id: str, request_id: str
) -> models.ApprovalRequest:
    request = db.scalar(
        select(models.ApprovalRequest).where(
            models.ApprovalRequest.id == request_id,
            models.ApprovalRequest.workspace_id == workspace_id,
        )
    )
    if request is None:
        raise AppError(404, "not_found", "Approval request not found")
    return request


def list_approval_requests(
    db: Session,
    workspace_id: str,
    *,
    status: Optional[RequestStatus],
    source_type: Optional[SourceType],
    limit: int,
    offset: int,
) -> tuple[list[models.ApprovalRequest], int]:
    filters = [models.ApprovalRequest.workspace_id == workspace_id]
    if status is not None:
        filters.append(models.ApprovalRequest.status == status.value)
    if source_type is not None:
        filters.append(models.ApprovalRequest.source_type == source_type.value)

    total = db.scalar(
        select(func.count()).select_from(models.ApprovalRequest).where(*filters)
    )
    items = list(
        db.scalars(
            select(models.ApprovalRequest)
            .where(*filters)
            .order_by(
                models.ApprovalRequest.created_at.desc(),
                models.ApprovalRequest.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
    )
    return items, int(total or 0)


def decide(
    db: Session,
    *,
    auth: AuthContext,
    workspace_id: str,
    request_id: str,
    decision: Decision,
    note: Optional[str],
    idempotency_key: Optional[str],
) -> tuple[dict, int, bool]:
    """Approve / reject / cancel. Returns (response_body, status_code, replayed)."""
    endpoint = f"POST:{workspace_id}:approval-requests:{request_id}:{decision}"
    request_hash = _request_hash({"decision": decision, "note": note})

    if idempotency_key is not None:
        stored = _check_idempotency(
            db, workspace_id, idempotency_key, endpoint, request_hash
        )
        if stored is not None:
            return stored.response_body, stored.response_code, True

    # FOR UPDATE protects against concurrent decisions on PostgreSQL;
    # SQLite ignores it (single writer anyway).
    request = db.scalar(
        select(models.ApprovalRequest)
        .where(
            models.ApprovalRequest.id == request_id,
            models.ApprovalRequest.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if request is None:
        raise AppError(404, "not_found", "Approval request not found")

    if decision in ("approve", "reject") and auth.user_id not in (
        request.reviewer_user_ids or []
    ):
        raise AppError(
            403,
            "not_a_reviewer",
            "Only assigned reviewers can approve or reject this request",
        )

    if request.status != RequestStatus.pending.value:
        raise AppError(
            409,
            "invalid_state",
            f"Approval request is already {request.status}",
        )

    now = utcnow()
    request.status = _DECISION_TO_STATUS[decision]
    request.decided_by = auth.user_id
    request.decided_at = now
    request.updated_at = now
    if decision == "approve":
        request.decision_comment = note
    else:
        request.decision_reason = note

    audit_details = {"comment": note} if decision == "approve" else {"reason": note}
    _audit(
        db,
        request,
        actor_user_id=auth.user_id,
        action=request.status,
        details=audit_details,
    )
    _emit_event(db, request, _DECISION_TO_EVENT[decision], actor_user_id=auth.user_id)

    body = _serialize(request)
    if idempotency_key is not None:
        _store_idempotency(
            db, workspace_id, idempotency_key, endpoint, request_hash, 200, body
        )

    replayed = _commit_with_idempotency_race_guard(
        db, workspace_id, idempotency_key, endpoint, request_hash
    )
    if replayed is not None:
        return replayed[0], replayed[1], True
    return body, 200, False
