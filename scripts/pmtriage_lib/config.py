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
# ``playbook/rules.md`` are now in ``skills/orchestrator.md`` (moved out of
# AGENTS.md, which now points sessions at the pmtriage-next design map).
SKILLS_DIR = os.path.join(PROJECT_ROOT, "skills")
AGENTS_PATH = os.path.join(SKILLS_DIR, "orchestrator.md")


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

# AI model configuration.  Precedence: --model / --patch-model flag, then the
# environment variable, then the pinned default below.  Pinned rather than
# left to opencode's own default because an unpinned model is an untracked
# variable under every comparison (journal #3 postscript): both early adwaita
# runs were judged by a model nobody had chosen.
#
#   PMTRIAGE_MODEL       — main orchestrator (classification, report writing)
#   PMTRIAGE_PATCH_MODEL — debug-build skill (diagnosis, patch generation)
#
# The two tiers are independent on purpose (journal #4): --model does not
# change the patch model.  Setting a variable to the empty string opts out of
# pinning and lets opencode choose; runs then record OPENCODE_DEFAULT.
DEFAULT_MODEL = "github-copilot/claude-opus-5.5"  # journal #7
DEFAULT_PATCH_MODEL = "github-copilot/claude-opus-5.5"
MODEL = os.environ.get("PMTRIAGE_MODEL", DEFAULT_MODEL)
PATCH_MODEL = os.environ.get("PMTRIAGE_PATCH_MODEL", DEFAULT_PATCH_MODEL)

#: Wall-clock limits per agent call, in seconds.  Nothing stopped a runaway
#: call before (a 303s triage call went unchecked in journal #7).  Sized from
#: the observed runs rather than frontdesk's 300s: legitimate triage calls
#: reached 271s, and debug-build unpacks and builds sources.
AGENT_TIMEOUT_S = int(os.environ.get("PMTRIAGE_AGENT_TIMEOUT", "600"))
PATCH_TIMEOUT_S = int(os.environ.get("PMTRIAGE_PATCH_TIMEOUT", "1800"))

#: Blocking reasons that mean binaries are missing.  ``no-binaries`` is the
#: all-architectures form of ``missingbuild`` ("has no binaries on any arch"),
#: typical of a new package that fails to build everywhere (mokomaze).  Both
#: need the build records.
BUILD_REASONS = frozenset({"missingbuild", "no-binaries"})

#: Recorded in place of a model name when none was passed to opencode, so the
#: run history never carries an empty, unattributable model.
OPENCODE_DEFAULT = "opencode-default"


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
