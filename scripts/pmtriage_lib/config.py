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

EXCUSES_FILENAME = "update_excuses_by_team.yaml"
EXCUSES_PATH = os.path.join(DATA_DIR, EXCUSES_FILENAME)
EXCUSES_URL = (
    "https://ubuntu-archive-team.ubuntu.com/proposed-migration/"
    + EXCUSES_FILENAME
)


def package_dir(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(reports_dir, package)


def facts_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "facts.yaml")


def report_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "report.md")


def action_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "action.yaml")
