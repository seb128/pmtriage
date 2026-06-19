#!/usr/bin/env python3
"""CLI: list the source packages a team has stuck in proposed.

Generalized from the original prototype: the team is a CLI argument and the
excuses path defaults to the local ``data/`` cache.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pmtriage_lib import config, excuses  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("team", help="team name, e.g. debcrafters-packages")
    parser.add_argument("--excuses", default=config.EXCUSES_PATH)
    args = parser.parse_args(argv)

    data = excuses.load_excuses(args.excuses)
    try:
        packages = excuses.package_names(data, args.team)
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if not packages:
        print(f"No packages in proposed for team '{args.team}'.")
        return 0

    print(f"Packages for team '{args.team}' ({len(packages)}):")
    for pkg in packages:
        print(f"  {pkg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
