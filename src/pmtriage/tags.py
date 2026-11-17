"""Every bug tag pmtriage sets, in one table (build plan, decision 7).

Case tags are working names until Sebastien checks them against Ubuntu's
official tag list before the first real filing (slice 7).
"""

UPDATE_EXCUSE = "update-excuse"

#: Tags beside the series and ``update-excuse``, per case.
CASE_TAGS: dict[str, list[str]] = {
    "leftover-binary": ["nbs", "leftover-binary"],
    "dropped-architecture": ["nbs", "dropped-architecture"],
    "ftbfs": ["ftbfs"],
    "missing-from-ubuntu": ["missing-from-ubuntu"],
    "mir-requirement": ["mir-requirement"],
}


def for_case(case: str, series: str) -> list[str]:
    return [series, UPDATE_EXCUSE, *CASE_TAGS[case]]
