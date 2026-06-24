"""Project paths and constants shared across scripts and the pmtriage wrapper."""

from __future__ import annotations

import os

# scripts/pmtriage_lib/config.py -> project root is three levels up.
PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

SCRIPTS_DIR = os.path.join(PROJECT_ROOT, "scripts")
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
REPORTS_DIR = os.path.join(PROJECT_ROOT, "reports")
PLAYBOOK_DIR = os.path.join(PROJECT_ROOT, "playbook")

# Full proposed-migration excuses (all packages, xz-compressed on the server).
FULL_EXCUSES_FILENAME = "update_excuses_full.yaml"
FULL_EXCUSES_PATH = os.path.join(DATA_DIR, FULL_EXCUSES_FILENAME)
FULL_EXCUSES_URL = (
    "https://people.canonical.com/~ubuntu-archive/proposed-migration/"
    "update_excuses.yaml"  # served as xz despite the .yaml extension
)

# Package → team mapping (lightweight JSON, used by ``pmtriage team``).
TEAM_MAPPING_FILENAME = "package-team-mapping.json"
TEAM_MAPPING_PATH = os.path.join(DATA_DIR, TEAM_MAPPING_FILENAME)
TEAM_MAPPING_URL = (
    "https://static-reports.ubuntu.com/package-team-mapping.json"
)


def package_dir(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(reports_dir, package)


def facts_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "facts.yaml")


def report_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "report.md")


def action_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "action.yaml")
