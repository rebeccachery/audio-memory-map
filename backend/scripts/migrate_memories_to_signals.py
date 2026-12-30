#!/usr/bin/env python3
"""One-time migration: copy legacy local memories.json records into the
signals store. Idempotent — safe to re-run; each memory's original id is
reused as its signal id, so already-migrated records are skipped.

Audio files in uploads/ are left untouched: memories and signals both
reference audio by the same audio_ref/filename, so existing files stay
reachable without any copying or renaming.
"""

import argparse
import shutil
import sys

from backend.models import SignalCreate, SignalResponse, SignalType
from backend.storage import LocalStorage, get_storage_client


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region-id", required=True, help="Region to assign migrated signals to")
    parser.add_argument(
        "--type", default=SignalType.STATUS.value, choices=[t.value for t in SignalType],
        help="SignalType to assign to migrated memories (default: status)",
    )
    args = parser.parse_args(argv)

    # Always read the legacy file directly (it only ever existed under
    # LocalStorage), regardless of which backend STORAGE_TYPE points the
    # migrated signals at.
    legacy_storage = LocalStorage()

    if not legacy_storage.db_path.exists():
        print(f"No legacy memories file found at {legacy_storage.db_path} — nothing to migrate.")
        return 0

    backup_path = legacy_storage.db_path.with_suffix(".json.bak")
    if backup_path.exists():
        print(f"Backup already exists at {backup_path}, leaving it as-is.")
    else:
        shutil.copy(legacy_storage.db_path, backup_path)
        print(f"Backed up {legacy_storage.db_path} -> {backup_path}")

    memories = legacy_storage.list_memories()
    if not memories:
        print("memories.json is empty — nothing to migrate.")
        return 0

    target_storage = get_storage_client()

    migrated = 0
    skipped = 0
    for memory in memories:
        memory_id = memory.get("id")
        if not memory_id:
            print(f"Skipping memory with no id: {memory!r}")
            continue

        if target_storage.get_signal(memory_id) is not None:
            skipped += 1
            continue

        transcript = memory.get("transcript") or ""
        payload = SignalCreate(
            region_id=args.region_id,
            type=args.type,
            lat=memory["lat"],
            lon=memory["lon"],
            transcript=transcript,
            title=memory.get("title"),
        )
        signal = SignalResponse.from_create(
            payload,
            signal_id=memory_id,
            audio_ref=memory["audio_ref"],
            transcript_original=transcript,
            embedding=memory.get("embedding") or [],
        )
        # from_create() defaults created_at/synced_at/captured_at all to
        # "now" — accurate for created_at/synced_at (this is when the
        # migration ran) but not for captured_at, which legacy memories
        # never recorded. Null it out rather than fabricate a capture time.
        signal = signal.model_copy(update={"captured_at": None})

        target_storage.save_signal(signal.model_dump())
        migrated += 1

    print(f"Migrated {migrated} memories to signals ({skipped} already migrated, skipped).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
