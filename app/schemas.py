from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel


class SourceType(str, Enum):
    publication = "publication"
    scenario = "scenario"
    edit = "edit"
    external = "external"


class RequestStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    cancelled = "cancelled"


class ApiModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
    )


class ApprovalRequestCreate(ApiModel):
    source_type: SourceType
    source_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=5000)
    reviewer_user_ids: list[str] = Field(min_length=1, max_length=50)

    @field_validator("reviewer_user_ids")
    @classmethod
    def validate_reviewer_ids(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for reviewer_id in value:
            reviewer_id = reviewer_id.strip()
            if not reviewer_id or len(reviewer_id) > 64:
                raise ValueError(
                    "each reviewer id must be a non-empty string up to 64 characters"
                )
            if reviewer_id not in cleaned:
                cleaned.append(reviewer_id)
        return cleaned


class ApproveBody(ApiModel):
    comment: Optional[str] = Field(default=None, max_length=2000)


class RejectBody(ApiModel):
    reason: str = Field(min_length=1, max_length=2000)


class CancelBody(ApiModel):
    reason: Optional[str] = Field(default=None, max_length=2000)


def _ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class ApprovalRequestOut(ApiModel):
    id: str
    workspace_id: str
    source_type: SourceType
    source_id: str
    title: str
    description: Optional[str]
    reviewer_user_ids: list[str]
    status: RequestStatus
    created_by: str
    decided_by: Optional[str]
    decided_at: Optional[datetime]
    decision_comment: Optional[str]
    decision_reason: Optional[str]
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", "decided_at", mode="after")
    @classmethod
    def normalize_tz(cls, value: Optional[datetime]) -> Optional[datetime]:
        # SQLite returns naive datetimes; all timestamps in this service are UTC.
        return _ensure_utc(value)


class ApprovalRequestListOut(ApiModel):
    items: list[ApprovalRequestOut]
    total: int
    limit: int
    offset: int
