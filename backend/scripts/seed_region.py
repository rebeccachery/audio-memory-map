#!/usr/bin/env python3
"""Seed a pilot region for local development. Honors STORAGE_TYPE (LOCAL or CLOUD)."""

import argparse
import secrets
import sys

from backend.models import RegionCreate, RegionResponse
from backend.storage import get_storage_client


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="Pilot Region")
    parser.add_argument("--min-lat", type=float, default=18.4)
    parser.add_argument("--max-lat", type=float, default=18.6)
    parser.add_argument("--min-lon", type=float, default=-72.4)
    parser.add_argument("--max-lon", type=float, default=-72.2)
    parser.add_argument("--language", default="ht")
    parser.add_argument(
        "--write-token",
        default=None,
        help="Use a fixed write token instead of generating a random one",
    )
    args = parser.parse_args(argv)

    payload = RegionCreate(
        name=args.name,
        min_lat=args.min_lat,
        max_lat=args.max_lat,
        min_lon=args.min_lon,
        max_lon=args.max_lon,
        default_language=args.language,
    )
    write_token = args.write_token or secrets.token_urlsafe(32)

    storage = get_storage_client()
    stored = storage.save_region(RegionResponse.from_create(payload).model_dump(), write_token)

    print(f"Created region: {stored['name']} ({stored['id']})")
    print(f"Write token (shown once — save it now): {write_token}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
