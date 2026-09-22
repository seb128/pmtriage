#!/usr/bin/env python3
"""CLI: build ``reports/<pkg>/facts.yaml`` for one package.

Thin wrapper over ``pmtriage_lib.prep.write_facts``.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pmtriage_lib import config, prep  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", help="source package name")
    parser.add_argument("--excuses", default=config.EXCUSES_PATH)
    parser.add_argument("--reports-dir", default=config.REPORTS_DIR)
    parser.add_argument(
        "--devel-series",
        default=None,
        help="override the development series (default: query Launchpad)",
    )
    parser.add_argument(
        "--recheck-bugs",
        action="store_true",
        help="gather linked-bug evidence so the agent can re-verify coverage",
    )
    args = parser.parse_args(argv)

    try:
        out = prep.write_facts(
            args.package,
            excuses_path=args.excuses,
            reports_dir=args.reports_dir,
            devel_series=args.devel_series,
            recheck_bugs=args.recheck_bugs,
        )
    except prep.PackageNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
