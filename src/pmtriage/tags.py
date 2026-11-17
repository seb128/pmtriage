"""Every bug tag pmtriage sets, in one table (build plan, decision 7).

Case tags are working names until Sebastien checks them against Ubuntu's
official tag list before the first real filing (slice 7).
"""

UPDATE_EXCUSE = "update-excuse"

#: The one tag that identifies each case on Launchpad (GLOSSARY.md, ticket 04).
CASE_TAG: dict[str, str] = {
    "leftover-binary": "leftover-binary",
    "dropped-architecture": "dropped-architecture",
    "ftbfs": "ftbfs",
    "missing-from-ubuntu": "missing-from-ubuntu",
    "mir-requirement": "mir-requirement",
}

#: Tags set beside the case tag that identify no case. ``nbs`` is shared by
#: the two NBS cases because archive admins rely on it (ticket 04).
EXTRA_TAGS: dict[str, list[str]] = {
    "leftover-binary": ["nbs"],
    "dropped-architecture": ["nbs"],
}


def for_case(case: str, series: str) -> list[str]:
    """Every tag a bug for ``case`` is filed with."""
    return [series, UPDATE_EXCUSE, *EXTRA_TAGS.get(case, []), CASE_TAG[case]]
