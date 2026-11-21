"""Is it in Ubuntu: what the release and -proposed pockets hold on one
architecture (slice 12; build plan, tech stack flag 3).

Launchpad's publication records do not resolve virtual packages, so the
``Packages`` indexes are read and kept as a compact map of names,
versions and Provides.
"""

from __future__ import annotations

import io
import lzma
import re
import time
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import IO, TYPE_CHECKING, Literal

from debian import deb822
from debian.debian_support import version_compare

from . import fetch

if TYPE_CHECKING:
    # Declared for type checkers only by python-debian.
    _Relation = deb822.PkgRelation.ParsedRelation

#: Where a relation can be met, best first.
Where = Literal["release", "proposed", "proposed-source", "missing"]


@dataclass(frozen=True)
class Resolution:
    """One clause of a relation (alternatives joined by ``|``) and where it is met."""

    relation: str
    where: Where


def _paragraphs(data: bytes) -> Iterable[deb822.Deb822]:
    return deb822.Packages.iter_paragraphs(io.BytesIO(data), use_apt_pkg=False)


#: dpkg's relation operators, by what ``version_compare`` must give.
_OPERATORS = {
    "<<": lambda c: c < 0,
    "<=": lambda c: c <= 0,
    "=": lambda c: c == 0,
    ">=": lambda c: c >= 0,
    ">>": lambda c: c > 0,
}


def _meets(version: str, constraint: tuple[str, str] | None) -> bool:
    if constraint is None:
        return True
    op, wanted = constraint
    return bool(_OPERATORS[op](version_compare(version, wanted)))


#: Virtual packages only some architectures provide: dropped
#: architecture's (slice 9), never missing from Ubuntu.
ARCHITECTURE_IS = "architecture-is-"
_SOURCE_RE = re.compile(r"^(\S+)(?: \((\S+)\))?$")


def _relations(text: str) -> list[list[_Relation]]:
    return deb822.PkgRelation.parse_relations(text) if text.strip() else []


def _names(field_value: str) -> list[str]:
    return [n.strip() for n in field_value.split(",") if n.strip()]


@dataclass
class _Pocket:
    """What one pocket holds on the architecture."""

    #: name -> the versions held
    versions: dict[str, list[str]] = field(default_factory=dict)
    #: virtual name -> the version each provider gives it (None: unversioned)
    provides: dict[str, list[str | None]] = field(default_factory=dict)
    #: (binary, source, source version) -> its Pre-Depends and Depends;
    #: kept for -proposed only, where the candidate's binaries are.
    depends: dict[tuple[str, str, str], str] | None = None

    def add(self, paragraph: deb822.Deb822) -> None:
        name, version = paragraph["Package"], paragraph["Version"]
        self.versions.setdefault(name, []).append(version)
        for clause in _relations(paragraph.get("Provides", "")):
            for p in clause:
                given = p["version"][1] if p["version"] else None
                self.provides.setdefault(p["name"], []).append(given)
        if self.depends is not None:
            m = _SOURCE_RE.match(paragraph.get("Source", name).strip())
            source, source_version = (m.group(1), m.group(2) or version) if m else (name, version)
            relations = [paragraph.get(f, "").strip() for f in ("Pre-Depends", "Depends")]
            self.depends[(name, source, source_version)] = ", ".join(r for r in relations if r)

    def meets(self, alt: _Relation) -> bool:
        constraint = alt["version"]
        if any(_meets(v, constraint) for v in self.versions.get(alt["name"], [])):
            return True
        # An unversioned Provides meets an unversioned dependency only (dpkg).
        return any(
            constraint is None if given is None else _meets(given, constraint)
            for given in self.provides.get(alt["name"], [])
        )


class ArchiveIndex:
    """What the release and -proposed pockets hold on one architecture."""

    def __init__(self, release: _Pocket, proposed: _Pocket, proposed_source: _Pocket) -> None:
        self._proposed = proposed
        #: Best first, as ``Where``.
        self._pockets: list[tuple[Where, _Pocket]] = [
            ("release", release),
            ("proposed", proposed),
            ("proposed-source", proposed_source),
        ]

    @classmethod
    def parse(
        cls,
        *,
        release: Iterable[bytes],
        proposed: Iterable[bytes],
        proposed_sources: Iterable[bytes],
    ) -> ArchiveIndex:
        """Each argument is a list of decompressed indexes, one per component."""
        held = _Pocket()
        for data in release:
            for p in _paragraphs(data):
                held.add(p)
        candidate = _Pocket(depends={})
        for data in proposed:
            for p in _paragraphs(data):
                candidate.add(p)
        # A binary of a source in -proposed not yet built here: its version
        # is taken as the source's (a binary with its own version is rare),
        # and its Provides are unknown.
        unbuilt = _Pocket()
        for data in proposed_sources:
            for p in _paragraphs(data):
                for b in _names(p.get("Binary", "")):
                    unbuilt.versions.setdefault(b, []).append(p["Version"])
        return cls(held, candidate, unbuilt)

    def depends(self, binary: str, source: str, source_version: str) -> str | None:
        """The Pre-Depends and Depends of a binary of ``source``
        ``source_version`` in -proposed; None if not published there."""
        assert self._proposed.depends is not None
        return self._proposed.depends.get((binary, source, source_version))

    def resolve(self, relations: str) -> list[Resolution]:
        """Where each clause of ``relations`` is met, ``architecture-is-*``
        names left out."""
        result = []
        for clause in _relations(relations):
            clause = [a for a in clause if not a["name"].startswith(ARCHITECTURE_IS)]
            if not clause:
                continue
            found: Where = next(
                (w for w, pocket in self._pockets if any(pocket.meets(a) for a in clause)),
                "missing",
            )
            result.append(Resolution(deb822.PkgRelation.str([clause]), found))
        return result


class ArchiveLookupFailedError(RuntimeError):
    """An archive index could not be read: nothing is known of that architecture."""


ARCHIVE_URL = "http://archive.ubuntu.com/ubuntu"
PORTS_URL = "http://ports.ubuntu.com/ubuntu-ports"
#: The architectures archive.ubuntu.com carries; the others are on ports.
_ON_ARCHIVE = frozenset({"amd64", "amd64v3", "i386"})
COMPONENTS = ("main", "restricted", "universe", "multiverse")
TIMEOUT_S = 120

Opener = Callable[..., IO[bytes]]
#: The default opener; tests replace it so that none reads the live archive.
_urlopen: Opener = urllib.request.urlopen


class Archive:
    """The archive indexes of the devel series, read on first use, one
    architecture at a time, and kept for the run. A failed read is kept
    too: the run does not try that architecture again."""

    def __init__(
        self,
        series: str,
        *,
        urlopen: Opener | None = None,
        sleep: Callable[[float], object] = time.sleep,
    ) -> None:
        self._series = series
        self._urlopen = urlopen or _urlopen
        self._sleep = sleep
        self._indexes: dict[str, ArchiveIndex | ArchiveLookupFailedError] = {}
        self._sources: list[bytes] | ArchiveLookupFailedError | None = None

    def index(self, architecture: str) -> ArchiveIndex:
        found = self._indexes.get(architecture)
        if found is None:
            try:
                found = self._read(architecture)
            except ArchiveLookupFailedError as exc:
                found = exc
            self._indexes[architecture] = found
        if isinstance(found, ArchiveLookupFailedError):
            raise found
        return found

    def _read(self, architecture: str) -> ArchiveIndex:
        base = ARCHIVE_URL if architecture in _ON_ARCHIVE else PORTS_URL
        release, proposed = (
            [
                self._download(f"{base}/dists/{pocket}/{c}/binary-{architecture}/Packages.xz")
                for c in COMPONENTS
            ]
            for pocket in (self._series, f"{self._series}-proposed")
        )
        return ArchiveIndex.parse(
            release=release, proposed=proposed, proposed_sources=self._proposed_sources()
        )

    def _proposed_sources(self) -> list[bytes]:
        if self._sources is None:
            try:
                self._sources = [
                    self._download(
                        f"{ARCHIVE_URL}/dists/{self._series}-proposed/{c}/source/Sources.xz"
                    )
                    for c in COMPONENTS
                ]
            except ArchiveLookupFailedError as exc:
                self._sources = exc
        if isinstance(self._sources, ArchiveLookupFailedError):
            raise self._sources
        return self._sources

    def _download(self, url: str) -> bytes:
        def attempt() -> bytes:
            with self._urlopen(url, timeout=TIMEOUT_S) as response:
                return lzma.decompress(response.read())

        try:
            return fetch.retrying(attempt, what=url, sleep=self._sleep)
        except fetch.FetchError as exc:
            raise ArchiveLookupFailedError(str(exc)) from exc
