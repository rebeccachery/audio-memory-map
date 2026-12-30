import os
from typing import Optional

from fastapi import HTTPException

from backend.storage import BaseStorage


def require_admin_key(x_admin_key: Optional[str]) -> None:
    expected = os.getenv("ADMIN_API_KEY")
    if not expected:
        raise HTTPException(status_code=500, detail="ADMIN_API_KEY is not configured")
    if x_admin_key is None:
        raise HTTPException(status_code=401, detail="X-Admin-Key header is required")
    if x_admin_key != expected:
        raise HTTPException(status_code=403, detail="Invalid admin key")


def require_region_write_token(storage: BaseStorage, region_id: str, x_region_token: Optional[str]) -> None:
    if x_region_token is None:
        raise HTTPException(status_code=401, detail="X-Region-Token header is required")
    if not storage.verify_region_write_token(str(region_id), x_region_token):
        raise HTTPException(status_code=403, detail="Invalid region token")
