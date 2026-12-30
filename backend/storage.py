import os
import json
import uuid
import hashlib
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional
import numpy as np

# Load Env config if available
from dotenv import load_dotenv
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_TYPE = os.getenv("STORAGE_TYPE", "LOCAL").upper()

ALLOWED_SIGNAL_COLUMNS = {
    "id", "region_id", "type", "urgency", "status", "title", "lat", "lon",
    "accuracy_m", "audio_ref", "audio_duration_s", "language_detected",
    "transcript_original", "transcript_status", "transcript_model", "categories", "reporter_hash", "client_id",
    "local_id", "captured_at", "captured_offline", "created_at", "synced_at",
    "embedding",
}

ALLOWED_REGION_COLUMNS = {
    "id", "name", "min_lat", "max_lat", "min_lon", "max_lon",
    "default_language", "write_token_hash", "created_at",
}


# What re-running speech-to-text may change on a stored signal.
TRANSCRIPT_COLUMNS = {
    "title", "transcript_original", "transcript_status", "transcript_model",
    "language_detected", "audio_duration_s",
}


def hash_write_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _json_default(value):
    # str(datetime) uses a space separator; isoformat() uses "T". Mixing the
    # two breaks lexicographic "since" comparisons against isoformat() inputs.
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


class BaseStorage:
    def save_audio(self, file_bytes: bytes, filename: str) -> str:
        """Saves raw audio and returns a path or URL reference."""
        raise NotImplementedError

    def get_audio_bytes(self, audio_ref: str) -> bytes:
        """Retrieves audio raw bytes."""
        raise NotImplementedError

    # --- Legacy /memories (deprecated, see P0-4) ---
    def save_memory(self, title: str, lat: float, lon: float, audio_ref: str, transcript: str = "", embedding: list = None) -> dict:
        raise NotImplementedError

    def list_memories(self) -> list:
        raise NotImplementedError

    # --- Signals ---
    def save_signal(self, signal: dict) -> dict:
        """Persist a signal and return the stored record.

        If a signal with the same (client_id, local_id) is already stored, no
        row is added and the existing record is returned. Callers must use
        the returned record: its id can differ from the one passed in.
        """
        raise NotImplementedError

    def get_signal(self, signal_id: str) -> Optional[dict]:
        raise NotImplementedError

    def list_signals(
        self,
        region_id: Optional[str] = None,
        since: Optional[datetime] = None,
        type: Optional[str] = None,
        urgency: Optional[str] = None,
        status: Optional[str] = None,
        min_lat: Optional[float] = None,
        max_lat: Optional[float] = None,
        min_lon: Optional[float] = None,
        max_lon: Optional[float] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list:
        raise NotImplementedError

    def get_signal_by_client_local(self, client_id: str, local_id: str) -> Optional[dict]:
        raise NotImplementedError

    def update_transcript(self, signal_id: str, fields: dict) -> Optional[dict]:
        """Update a signal's TRANSCRIPT_COLUMNS and return the stored record,
        or None if there is no such signal."""
        raise NotImplementedError

    # --- Regions ---
    def save_region(self, region: dict, write_token: str) -> dict:
        raise NotImplementedError

    def get_region(self, region_id: str) -> Optional[dict]:
        raise NotImplementedError

    def list_regions(self) -> list:
        raise NotImplementedError

    def verify_region_write_token(self, region_id: str, token: str) -> bool:
        region = self.get_region(region_id)
        if region is None:
            return False
        return region.get("write_token_hash") == hash_write_token(token)


class LocalStorage(BaseStorage):
    def __init__(self):
        data_dir_name = os.getenv("LOCAL_DATA_DIR", "data")
        upload_dir_name = os.getenv("LOCAL_UPLOAD_DIR", "uploads")

        self.data_dir = BASE_DIR / data_dir_name
        self.upload_dir = BASE_DIR / upload_dir_name

        self.data_dir.mkdir(exist_ok=True)
        self.upload_dir.mkdir(exist_ok=True)

        self.db_path = self.data_dir / "memories.json"
        self.signals_path = self.data_dir / "signals.json"
        self.regions_path = self.data_dir / "regions.json"
        # Guards every read-modify-write of the JSON files: FastAPI runs sync
        # endpoints in a thread pool. One process only; use CLOUD for more.
        self._lock = threading.RLock()

    def _load_json(self, path: Path) -> list:
        if not path.exists():
            return []
        try:
            with open(path, "r") as f:
                return json.load(f)
        except Exception:
            return []

    def _save_json(self, path: Path, data: list):
        # Write then rename, so a crash mid-write can't leave a truncated file
        # (which _load_json would read as empty, and the next save overwrite).
        tmp_path = path.with_name(path.name + ".tmp")
        with open(tmp_path, "w") as f:
            json.dump(data, f, indent=2, default=_json_default)
        os.replace(tmp_path, path)

    def _load_db(self) -> list:
        return self._load_json(self.db_path)

    def _save_db(self, data: list):
        self._save_json(self.db_path, data)

    def save_audio(self, file_bytes: bytes, filename: str) -> str:
        file_id = str(uuid.uuid4())
        ext = os.path.splitext(filename)[1] or ".wav"
        dest_filename = f"{file_id}{ext}"
        dest_path = self.upload_dir / dest_filename

        with open(dest_path, "wb") as f:
            f.write(file_bytes)

        # Return filename relative to uploads dir or unique id
        return dest_filename

    def get_audio_bytes(self, audio_ref: str) -> bytes:
        file_path = self.upload_dir / audio_ref
        if not file_path.exists():
            raise FileNotFoundError(f"Audio file {audio_ref} not found locally.")
        with open(file_path, "rb") as f:
            return f.read()

    # --- Legacy /memories ---
    def save_memory(self, title: str, lat: float, lon: float, audio_ref: str, transcript: str = "", embedding: list = None) -> dict:
        memory_id = str(uuid.uuid4())

        memory = {
            "id": memory_id,
            "title": title,
            "lat": lat,
            "lon": lon,
            "audio_ref": audio_ref,
            "transcript": transcript,
            "embedding": embedding or []
        }
        with self._lock:
            db = self._load_db()
            db.append(memory)
            self._save_db(db)
        return memory

    def list_memories(self) -> list:
        return self._load_db()

    # --- Signals ---
    def save_signal(self, signal: dict) -> dict:
        record = dict(signal)
        record.setdefault("id", str(uuid.uuid4()))
        client_id = record.get("client_id")
        local_id = record.get("local_id")
        with self._lock:
            # Same rule as the signals_client_local_unique index in Postgres.
            if client_id is not None and local_id is not None:
                existing = self.get_signal_by_client_local(client_id, local_id)
                if existing is not None:
                    return existing
            signals = self._load_json(self.signals_path)
            signals.append(record)
            self._save_json(self.signals_path, signals)
        return record

    def get_signal(self, signal_id: str) -> Optional[dict]:
        for record in self._load_json(self.signals_path):
            if str(record.get("id")) == str(signal_id):
                return record
        return None

    def list_signals(
        self,
        region_id: Optional[str] = None,
        since: Optional[datetime] = None,
        type: Optional[str] = None,
        urgency: Optional[str] = None,
        status: Optional[str] = None,
        min_lat: Optional[float] = None,
        max_lat: Optional[float] = None,
        min_lon: Optional[float] = None,
        max_lon: Optional[float] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list:
        records = self._load_json(self.signals_path)

        if region_id is not None:
            records = [r for r in records if str(r.get("region_id")) == str(region_id)]
        if type is not None:
            records = [r for r in records if r.get("type") == type]
        if urgency is not None:
            records = [r for r in records if r.get("urgency") == urgency]
        if status is not None:
            records = [r for r in records if r.get("status") == status]
        if since is not None:
            since_str = since.isoformat() if hasattr(since, "isoformat") else since
            records = [r for r in records if (r.get("created_at") or "") >= since_str]
        if None not in (min_lat, max_lat, min_lon, max_lon):
            records = [
                r for r in records
                if min_lat <= r.get("lat", 0) <= max_lat and min_lon <= r.get("lon", 0) <= max_lon
            ]

        records.sort(key=lambda r: r.get("created_at") or "", reverse=True)
        return records[offset:offset + limit]

    def get_signal_by_client_local(self, client_id: str, local_id: str) -> Optional[dict]:
        for record in self._load_json(self.signals_path):
            if record.get("client_id") == client_id and record.get("local_id") == local_id:
                return record
        return None

    def update_transcript(self, signal_id: str, fields: dict) -> Optional[dict]:
        changes = {k: v for k, v in fields.items() if k in TRANSCRIPT_COLUMNS}
        with self._lock:
            signals = self._load_json(self.signals_path)
            for record in signals:
                if str(record.get("id")) == str(signal_id):
                    record.update(changes)
                    self._save_json(self.signals_path, signals)
                    return record
        return None

    # --- Regions ---
    def save_region(self, region: dict, write_token: str) -> dict:
        record = dict(region)
        record.setdefault("id", str(uuid.uuid4()))
        record["write_token_hash"] = hash_write_token(write_token)
        with self._lock:
            regions = self._load_json(self.regions_path)
            regions.append(record)
            self._save_json(self.regions_path, regions)
        return {k: v for k, v in record.items() if k != "write_token_hash"}

    def get_region(self, region_id: str) -> Optional[dict]:
        for record in self._load_json(self.regions_path):
            if str(record.get("id")) == str(region_id):
                return record
        return None

    def list_regions(self) -> list:
        return self._load_json(self.regions_path)


def _adapt_value(value):
    # psycopg2 has no default adapter for uuid.UUID unless register_uuid() is
    # called globally; stringify explicitly instead of relying on that.
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _insert_returning(cursor, table: str, allowed_columns: set, record: dict) -> dict:
    columns = [c for c in record if c in allowed_columns and record[c] is not None]
    column_list = ", ".join(columns)
    placeholders = ", ".join(["%s"] * len(columns))
    values = [_adapt_value(record[c]) for c in columns]

    cursor.execute(
        f"INSERT INTO {table} ({column_list}) VALUES ({placeholders}) RETURNING *;",
        values,
    )
    return dict(cursor.fetchone())


class CloudStorage(BaseStorage):
    """
    Simulated or production integration for AWS S3 (for audio storage)
    and PostgreSQL (for metadata/embeddings). Falls back nicely with helpful warnings.
    """
    def __init__(self):
        # We will attempt to import psycopg2 and boto3 here.
        # If credentials aren't set, we log warnings or fallback to local files.
        self.s3_bucket = os.getenv("S3_BUCKET_NAME")
        self.db_url = os.getenv("POSTGRES_URL")

        # Fallback to local storage internally if cloud configs aren't supplied
        self.fallback = LocalStorage()

        self.has_s3 = bool(self.s3_bucket and os.getenv("AWS_ACCESS_KEY_ID"))
        self.has_db = bool(self.db_url)

    def save_audio(self, file_bytes: bytes, filename: str) -> str:
        if not self.has_s3:
            print("Warning: AWS S3 configs missing, falling back to local file storage for audio.")
            return self.fallback.save_audio(file_bytes, filename)

        import boto3
        s3 = boto3.client('s3')
        file_id = str(uuid.uuid4())
        ext = os.path.splitext(filename)[1] or ".wav"
        s3_key = f"audio/{file_id}{ext}"

        s3.put_object(Bucket=self.s3_bucket, Key=s3_key, Body=file_bytes)
        return f"s3://{self.s3_bucket}/{s3_key}"

    def get_audio_bytes(self, audio_ref: str) -> bytes:
        if not audio_ref.startswith("s3://"):
            return self.fallback.get_audio_bytes(audio_ref)

        import boto3
        s3 = boto3.client('s3')
        # Parse s3://bucket/key
        parts = audio_ref.replace("s3://", "").split("/", 1)
        bucket = parts[0]
        key = parts[1]

        response = s3.get_object(Bucket=bucket, Key=key)
        return response['Body'].read()

    # --- Legacy /memories ---
    # There is no `memories` table in the current schema (see migration 002,
    # which only creates `regions`/`signals`) — these now always delegate to
    # local JSON storage rather than issuing a doomed INSERT/SELECT. Replaced
    # by /signals in P0-4.
    def save_memory(self, title: str, lat: float, lon: float, audio_ref: str, transcript: str = "", embedding: list = None) -> dict:
        print("Deprecation warning: /memories is deprecated and stored locally; migrate to /signals (P0-4).")
        return self.fallback.save_memory(title, lat, lon, audio_ref, transcript, embedding)

    def list_memories(self) -> list:
        print("Deprecation warning: /memories is deprecated and stored locally; migrate to /signals (P0-4).")
        return self.fallback.list_memories()

    # --- Signals ---
    def save_signal(self, signal: dict) -> dict:
        if not self.has_db:
            print("Warning: PostgreSQL config missing, falling back to local JSON storage for signals.")
            return self.fallback.save_signal(signal)

        import psycopg2.errors
        from psycopg2.extras import RealDictCursor
        from backend.db.connection import get_db_connection

        conn = get_db_connection()
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            try:
                record = _insert_returning(cur, "signals", ALLOWED_SIGNAL_COLUMNS, signal)
                conn.commit()
            except psycopg2.errors.UniqueViolation:
                # Concurrent retry of the same (client_id, local_id) landed
                # between our caller's existence check and this insert —
                # treat it as the idempotent-retry case it is, not an error.
                conn.rollback()
                client_id = signal.get("client_id")
                local_id = signal.get("local_id")
                if client_id is not None and local_id is not None:
                    existing = self.get_signal_by_client_local(client_id, local_id)
                    if existing is not None:
                        return existing
                raise
            cur.close()
            return record
        finally:
            conn.close()

    def get_signal(self, signal_id: str) -> Optional[dict]:
        if not self.has_db:
            return self.fallback.get_signal(signal_id)

        from psycopg2.extras import RealDictCursor
        from backend.db.connection import get_db_connection

        conn = get_db_connection()
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT * FROM signals WHERE id = %s;", (signal_id,))
            row = cur.fetchone()
            cur.close()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_signals(
        self,
        region_id: Optional[str] = None,
        since: Optional[datetime] = None,
        type: Optional[str] = None,
        urgency: Optional[str] = None,
        status: Optional[str] = None,
        min_lat: Optional[float] = None,
        max_lat: Optional[float] = None,
        min_lon: Optional[float] = None,
        max_lon: Optional[float] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list:
        if not self.has_db:
            return self.fallback.list_signals(
                region_id=region_id, since=since, type=type,
                urgency=urgency, status=status,
                min_lat=min_lat, max_lat=max_lat, min_lon=min_lon, max_lon=max_lon,
                limit=limit, offset=offset,
            )

        from psycopg2.extras import RealDictCursor
        from backend.db.connection import get_db_connection

        clauses = []
        params: list = []
        if region_id is not None:
            clauses.append("region_id = %s")
            params.append(region_id)
        if type is not None:
            clauses.append("type = %s")
            params.append(type)
        if urgency is not None:
            clauses.append("urgency = %s")
            params.append(urgency)
        if status is not None:
            clauses.append("status = %s")
            params.append(status)
        if since is not None:
            clauses.append("created_at >= %s")
            params.append(since)
        if None not in (min_lat, max_lat, min_lon, max_lon):
            # Bounding-box overlap test on the geography column, backed by
            # the signals_geom_idx GiST index (see migration 002).
            clauses.append("geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)::geography")
            params.extend([min_lon, min_lat, max_lon, max_lat])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])

        conn = get_db_connection()
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                f"SELECT * FROM signals {where_sql} ORDER BY created_at DESC LIMIT %s OFFSET %s;",
                params,
            )
            rows = cur.fetchall()
            cur.close()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_signal_by_client_local(self, client_id: str, local_id: str) -> Optional[dict]:
        if not self.has_db:
            return self.fallback.get_signal_by_client_local(client_id, local_id)

        from psycopg2.extras import RealDictCursor
        from backend.db.connection import get_db_connection

        conn = get_db_connection()
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                "SELECT * FROM signals WHERE client_id = %s AND local_id = %s;",
                (client_id, local_id),
            )
            row = cur.fetchone()
            cur.close()
            return dict(row) if row else None
        finally:
            conn.close()

    def update_transcript(self, signal_id: str, fields: dict) -> Optional[dict]:
        if not self.has_db:
            return self.fallback.update_transcript(signal_id, fields)

        from psycopg2.extras import RealDictCursor
        from backend.db.connection import get_db_connection

        columns = [c for c in fields if c in TRANSCRIPT_COLUMNS]
        assignments = ", ".join(f"{c} = %s" for c in columns)
        values = [_adapt_value(fields[c]) for c in columns]

        conn = get_db_connection()
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(f"UPDATE signals SET {assignments} WHERE id = %s RETURNING *;", [*values, signal_id])
            row = cur.fetchone()
            conn.commit()
            cur.close()
            return dict(row) if row else None
        finally:
            conn.close()

    # --- Regions ---
    def save_region(self, region: dict, write_token: str) -> dict:
        if not self.has_db:
            print("Warning: PostgreSQL config missing, falling back to local JSON storage for regions.")
            return self.fallback.save_region(region, write_token)

        from psycopg2.extras import RealDictCursor
        from backend.db.connection import get_db_connection

        record = dict(region)
        record["write_token_hash"] = hash_write_token(write_token)

        conn = get_db_connection()
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            row = _insert_returning(cur, "regions", ALLOWED_REGION_COLUMNS, record)
            conn.commit()
            cur.close()
            row.pop("write_token_hash", None)
            return row
        finally:
            conn.close()

    def get_region(self, region_id: str) -> Optional[dict]:
        if not self.has_db:
            return self.fallback.get_region(region_id)

        from psycopg2.extras import RealDictCursor
        from backend.db.connection import get_db_connection

        conn = get_db_connection()
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT * FROM regions WHERE id = %s;", (region_id,))
            row = cur.fetchone()
            cur.close()
            return dict(row) if row else None
        finally:
            conn.close()

    def list_regions(self) -> list:
        if not self.has_db:
            return self.fallback.list_regions()

        from psycopg2.extras import RealDictCursor
        from backend.db.connection import get_db_connection

        conn = get_db_connection()
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT * FROM regions;")
            rows = cur.fetchall()
            cur.close()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# Factory pattern helper
def get_storage_client() -> BaseStorage:
    if STORAGE_TYPE == "CLOUD":
        return CloudStorage()
    return LocalStorage()
