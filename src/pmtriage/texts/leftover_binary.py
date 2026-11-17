"""Bug text for a leftover binary in -proposed."""

from __future__ import annotations

from ..facts import PackageFacts


def title(facts: PackageFacts, binaries: list[str]) -> str:
    return (
        f"{facts.source} {facts.new_version}: remove leftover binary "
        f"{', '.join(binaries)} from -proposed"
    )


def body(facts: PackageFacts, series: str, leftovers: list[tuple[str, str, list[str]]]) -> str:
    """``leftovers`` is ``(binary, from_version, architectures)`` per binary."""
    published = "\n".join(
        f"  {binary} {version}: {', '.join(arches)}" for binary, version, arches in leftovers
    )
    lines = "\n".join(
        f"  old binaries left on {o.architecture}: {', '.join(o.binaries)} (from {o.from_version})"
        for o in facts.old_binaries_left
    )
    return (
        f"{facts.source} {facts.new_version} in {series}-proposed cannot migrate: an earlier\n"
        f"upload to -proposed built binary packages that this version no longer builds,\n"
        f"and they are still published in {series}-proposed:\n"
        f"\n{published}\n\n"
        f"Launchpad shows no publication of them from {facts.new_version}. Please delete\n"
        f"them from {series}-proposed so that proposed-migration can advance the package.\n"
        f"\nproposed-migration excuse lines:\n{lines}\n"
    )
