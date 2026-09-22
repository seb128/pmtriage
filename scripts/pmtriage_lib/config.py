"""Project paths and constants shared across scripts and the pmtriage wrapper."""

from __future__ import annotations

import glob
import os

# scripts/pmtriage_lib/config.py -> project root is three levels up.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SCRIPTS_DIR = os.path.join(PROJECT_ROOT, "scripts")
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
REPORTS_DIR = os.path.join(PROJECT_ROOT, "reports")

# Durable triage knowledge. Editing any of it must invalidate cached analysis,
# so these are inputs to the freshness check in ``prep.outputs_up_to_date``.
# Phase 11 moved the old ``playbook/*.md`` here; the rules that lived in
# ``playbook/rules.md`` are now in AGENTS.md.
SKILLS_DIR = os.path.join(PROJECT_ROOT, "skills")
AGENTS_PATH = os.path.join(PROJECT_ROOT, "AGENTS.md")


def knowledge_files(skills_dir: str = SKILLS_DIR, agents_path: str = AGENTS_PATH) -> list[str]:
    """Every file whose content can change a classification."""
    return [agents_path, *glob.glob(os.path.join(skills_dir, "*", "SKILL.md"))]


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
TEAM_MAPPING_URL = "https://static-reports.ubuntu.com/package-team-mapping.json"

# Current Ubuntu development series.  Update manually at the start of each cycle.
DEVEL_SERIES = "stonking"

# AI model configuration.  Both can be overridden by environment variables or
# the --model / --patch-model CLI flags.  Leave empty to use the backend's
# own default model.
#
#   PMTRIAGE_MODEL       — main orchestrator (classification, report writing)
#   PMTRIAGE_PATCH_MODEL — debug-build skill (patch generation); defaults to
#                          PMTRIAGE_MODEL when unset so a single --model flag
#                          covers simple cases
MODEL = os.environ.get("PMTRIAGE_MODEL", "")
PATCH_MODEL = os.environ.get("PMTRIAGE_PATCH_MODEL", "") or MODEL


def package_dir(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(reports_dir, package)


def facts_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "facts.yaml")


def report_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "report.md")


def action_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "action.yaml")


def debug_build_path(package: str, reports_dir: str = REPORTS_DIR) -> str:
    return os.path.join(package_dir(package, reports_dir), "debug_build.yaml")
