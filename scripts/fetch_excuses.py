#!/usr/bin/env python3
"""CLI: fetch the proposed-migration excuses YAML into the local ``data/`` cache.

Thin wrapper over ``pmtriage_lib.fetch``; only re-downloads when the cache is
missing or stale.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pmtriage_lib import config, fetch  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", default=config.EXCUSES_PATH)
    parser.add_argument("--url", default=config.EXCUSES_URL)
    parser.add_argument("--max-age-hours", type=float, default=6.0)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    if not args.force and fetch.is_fresh(args.dest, args.max_age_hours):
        print(f"excuses cache is fresh: {args.dest}", file=sys.stderr)
        return 0

    print(f"fetching {args.url} -> {args.dest}", file=sys.stderr)
    fetch.fetch(args.dest, args.url)
    print(f"fetched {os.path.getsize(args.dest)} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
