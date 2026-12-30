from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel


class SyncBatchItemResult(BaseModel):
    local_id: str
    status: Literal["created", "duplicate", "error"]
    signal_id: Optional[UUID] = None
    error: Optional[str] = None


class SyncBatchResponse(BaseModel):
    results: list[SyncBatchItemResult]
