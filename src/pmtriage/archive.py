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
from functools import cache
from typing import IO, TYPE_CHECKING, Literal

from debian import deb822

# python-debian's wildcard matching over dpkg's own tables; private by
# name, but the only implementation short of running dpkg-architecture.
from debian._arch_table import DpkgArchTable
from debian.debian_support import version_compare

from . import fetch
from .lp_read import LookupFailedError

if TYPE_CHECKING:
    # Declared for type checkers only by python-debian.
    _Relation = deb822.PkgRelation.ParsedRelation

#: Where a relation can be met, best first; ``unresolved``: it names
#: another architecture (``foo:i386``), whose index this is not.
Where = Literal["release", "proposed", "proposed-source", "unresolved", "missing"]


@dataclass(frozen=True)
class Resolution:
    """One clause of a relation (alternatives joined by ``|``) and where it is met."""

    relation: str
    where: Where


def _paragraphs(data: bytes) -> Iterable[deb822.Deb822]:
    return deb822.Packages.iter_paragraphs(io.BytesIO(data), use_apt_pkg=False)


#: dpkg's relation operators, by what ``version_compare`` must give;
#: ``<`` and ``>`` are the deprecated forms of ``<=`` and ``>=``.
_OPERATORS = {
    "<<": lambda c: c < 0,
    "<=": lambda c: c <= 0,
    "<": lambda c: c <= 0,
    "=": lambda c: c == 0,
    ">=": lambda c: c >= 0,
    ">": lambda c: c >= 0,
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
#: The qualifiers any architecture's index can judge; another names an
#: architecture, judged only by that architecture's index.
_QUALIFIERS = (None, "any", "native")

#: Architectures only the sources on an allowlist build on (ticket 13): a
#: source in -proposed is about to build there only with a build record.
PARTIAL_ARCHITECTURES = frozenset({"i386"})

#: Whether ``source`` ``version`` will build on the index's architecture.
BuiltHere = Callable[[str, str], bool]

#: Launchpad architectures dpkg does not know, built wherever their base
#: architecture is (verilator 5.048-1 built amd64v3 from ``any``).
_VARIANT_OF = {"amd64v3": "amd64"}


@cache
def _arch_table() -> DpkgArchTable:
    return DpkgArchTable.load_arch_table()


def _base(architecture: str) -> str:
    return _VARIANT_OF.get(architecture, architecture)


def matches_wildcard(architecture: str, wildcard: str) -> bool:
    """True if a dpkg architecture wildcard (``any``, ``linux-any``,
    ``any-amd64``, ``amd64``) covers ``architecture``; ``all`` covers none."""
    return bool(_arch_table().matches_architecture(_base(architecture), wildcard))


def _relations(text: str) -> list[list[_Relation]]:
    return deb822.PkgRelation.parse_relations(text) if text.strip() else []


def _names(field_value: str) -> list[str]:
    return [n.strip() for n in field_value.split(",") if n.strip()]


def _package_list(field_value: str) -> dict[str, list[str]]:
    """Binary name -> its ``arch=`` wildcards, from a ``Package-List`` field."""
    arches = {}
    for line in field_value.splitlines():
        words = line.split()
        for w in words[4:]:
            if w.startswith("arch="):
                arches[words[0]] = w.removeprefix("arch=").split(",")
    return arches


def _built_on(wildcards: list[str], architecture: str) -> bool:
    """``all`` is built once and published on every architecture."""
    return any(w == "all" or matches_wildcard(architecture, w) for w in wildcards)


@dataclass(frozen=True)
class Provider:
    """A binary that meets a relation clause, and the source that builds it."""

    binary: str
    source: str
    source_version: str
    where: Where


@dataclass(frozen=True)
class _Held:
    """A version a pocket holds, as a package or through Provides."""

    #: None: an unversioned Provides.
    version: str | None
    #: The package's ``Multi-Arch``; None when unknown (not yet built).
    multi_arch: str | None
    #: (source, version) of a binary not yet built on this architecture
    #: (``proposed-source``); None for one built elsewhere (``all``).
    unbuilt_from: tuple[str, str] | None = None
    #: The binary holding it (the providing one, for a Provides), with its
    #: (source, source version); None for a binary not yet built.
    binary: str | None = None
    built_from: tuple[str, str] | None = None


def _allowed(held: _Held, alt: _Relation) -> bool:
    """``foo:any`` needs ``Multi-Arch: allowed`` (deb-control(5)),
    ``foo:native`` anything but ``Multi-Arch: foreign``
    (deb-src-control(5)); an unknown Multi-Arch is taken as allowing
    either."""
    if held.multi_arch is None:
        return True
    if alt["archqual"] == "any":
        return held.multi_arch == "allowed"
    if alt["archqual"] == "native":
        return held.multi_arch != "foreign"
    return True


@dataclass
class _Pocket:
    """What one pocket holds on the architecture."""

    packages: dict[str, list[_Held]] = field(default_factory=dict)
    provides: dict[str, list[_Held]] = field(default_factory=dict)
    #: (binary, source, source version) -> its Pre-Depends and Depends.
    depends: dict[tuple[str, str, str], str] = field(default_factory=dict)
    #: The sources with an architecture-specific binary here (not ``all``).
    specific_sources: set[str] = field(default_factory=set)

    def add(self, paragraph: deb822.Deb822) -> None:
        name, version = paragraph["Package"], paragraph["Version"]
        multi_arch = paragraph.get("Multi-Arch", "no")
        m = _SOURCE_RE.match(paragraph.get("Source", name).strip())
        source, source_version = (m.group(1), m.group(2) or version) if m else (name, version)
        built = (source, source_version)
        self.packages.setdefault(name, []).append(
            _Held(version, multi_arch, binary=name, built_from=built)
        )
        for clause in _relations(paragraph.get("Provides", "")):
            for p in clause:
                given = p["version"][1] if p["version"] else None
                self.provides.setdefault(p["name"], []).append(
                    _Held(given, multi_arch, binary=name, built_from=built)
                )
        relations = [paragraph.get(f, "").strip() for f in ("Pre-Depends", "Depends")]
        self.depends[(name, source, source_version)] = ", ".join(r for r in relations if r)
        if paragraph.get("Architecture", "") != "all":
            self.specific_sources.add(source)

    def held(self, alt: _Relation) -> list[_Held]:
        """What meets ``alt`` here as built binaries, packages before
        Provides, Multi-Arch not judged."""
        constraint = alt["version"]
        found = [
            h
            for h in self.packages.get(alt["name"], [])
            if h.version is not None and _meets(h.version, constraint)
        ]
        found += [
            h
            for h in self.provides.get(alt["name"], [])
            if (constraint is None if h.version is None else _meets(h.version, constraint))
        ]
        return [h for h in found if h.built_from is not None]

    def meets(self, alt: _Relation, built_here: BuiltHere | None = None) -> bool:
        """Multi-Arch judged as ``_allowed``. ``built_here`` judges a binary
        not yet built by its source, last: only a binary that meets the
        relation otherwise costs a read."""
        constraint = alt["version"]

        def allowed(held: _Held) -> bool:
            return _allowed(held, alt)

        def will_build(held: _Held) -> bool:
            return (
                held.unbuilt_from is None or built_here is None or built_here(*held.unbuilt_from)
            )

        if any(
            allowed(h)
            and h.version is not None
            and _meets(h.version, constraint)
            and will_build(h)
            for h in self.packages.get(alt["name"], [])
        ):
            return True
        # An unversioned Provides meets an unversioned dependency only (dpkg).
        return any(
            allowed(h)
            and (constraint is None if h.version is None else _meets(h.version, constraint))
            for h in self.provides.get(alt["name"], [])
        )


class ArchiveIndex:
    """What the release and -proposed pockets hold on one architecture."""

    def __init__(
        self, architecture: str, release: _Pocket, proposed: _Pocket, proposed_source: _Pocket
    ) -> None:
        self._architecture = architecture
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
        architecture: str,
        *,
        release: Iterable[bytes],
        proposed: Iterable[bytes],
        proposed_sources: Iterable[bytes],
    ) -> ArchiveIndex:
        """Each keyword argument is a list of decompressed indexes, one per
        component. A stanza without ``Package`` or ``Version`` raises
        ``KeyError``, ``Sources`` stanzas included."""
        held = _Pocket()
        for data in release:
            for p in _paragraphs(data):
                held.add(p)
        candidate = _Pocket()
        for data in proposed:
            for p in _paragraphs(data):
                candidate.add(p)
        # A binary of a source in -proposed not yet built here, on the
        # architectures its Package-List (else the source's Architecture
        # field) builds it on; a source with neither shows nothing. Its
        # version is taken as the source's (a binary with its own version
        # is rare); its Provides and Multi-Arch are unknown. One already
        # built is judged from its own stanza only.
        unbuilt = _Pocket()
        for data in proposed_sources:
            for p in _paragraphs(data):
                source, version = p["Package"], p["Version"]
                listed = _package_list(p.get("Package-List", ""))
                default = p.get("Architecture", "").split()
                for b in _names(p.get("Binary", "")):
                    if (b, source, version) in candidate.depends:
                        continue
                    wildcards = listed.get(b, default)
                    if not _built_on(wildcards, architecture):
                        continue
                    # Built on this architecture, it needs a build record
                    # here; ``all`` alone is built elsewhere (review of the
                    # ticket 13 follow-up).
                    here = any(matches_wildcard(architecture, w) for w in wildcards)
                    unbuilt.packages.setdefault(b, []).append(
                        _Held(version, None, (source, version) if here else None)
                    )
        return cls(architecture, held, candidate, unbuilt)

    def depends(self, binary: str, source: str, source_version: str) -> str | None:
        """The Pre-Depends and Depends of a binary of ``source``
        ``source_version`` in -proposed; None if not published there."""
        return self._proposed.depends.get((binary, source, source_version))

    def binary_depends(self, binary: str, source: str, source_version: str) -> str | None:
        """The Pre-Depends and Depends of a binary of ``source``
        ``source_version`` in either pocket; None if neither publishes it."""
        for _, pocket in self._pockets[:2]:
            found = pocket.depends.get((binary, source, source_version))
            if found is not None:
                return found
        return None

    def has_specific_binaries(self, source: str) -> bool:
        """Whether the release pocket holds an architecture-specific binary
        of ``source`` here (``Architecture: all`` ones are on every
        architecture)."""
        return source in self._pockets[0][1].specific_sources

    def providers(self, relation: str) -> list[Provider]:
        """The built binaries meeting the one clause ``relation``, in the
        order of its alternatives, release before -proposed; qualifiers and
        Multi-Arch judged as by ``resolve``."""
        result = []
        for clause in _relations(relation):
            for alt in clause:
                qualifier = alt["archqual"]
                if qualifier not in _QUALIFIERS and _base(qualifier or "") != _base(
                    self._architecture
                ):
                    continue
                for where, pocket in self._pockets[:2]:
                    for h in pocket.held(alt):
                        if not _allowed(h, alt):
                            continue
                        assert h.binary is not None and h.built_from is not None
                        p = Provider(h.binary, *h.built_from, where)
                        if p not in result:
                            result.append(p)
        return result

    def resolve(self, relations: str, built_here: BuiltHere | None = None) -> list[Resolution]:
        """Where each clause of ``relations`` is met, ``architecture-is-*``
        names left out. The relation is kept as written. With
        ``built_here``, a binary of a -proposed source not yet built counts
        only if it is true of that source and version."""
        result = []
        for clause in _relations(relations):
            clause = [a for a in clause if not a["name"].startswith(ARCHITECTURE_IS)]
            if not clause:
                continue
            judged = [
                a
                for a in clause
                if a["archqual"] in _QUALIFIERS
                or _base(a["archqual"] or "") == _base(self._architecture)
            ]
            found: Where = next(
                (
                    w
                    for w, pocket in self._pockets
                    if any(pocket.meets(a, built_here) for a in judged)
                ),
                "missing" if len(judged) == len(clause) else "unresolved",
            )
            result.append(Resolution(deb822.PkgRelation.str([clause]), found))
        return result


@dataclass(frozen=True)
class SourceStanza:
    """One version of a source, from a ``Sources`` index."""

    name: str
    version: str
    pocket: Literal["release", "proposed"]
    #: The ``Architecture:`` field's wildcards.
    architecture: list[str]
    #: Binary name -> its ``arch=`` wildcards, from ``Package-List``.
    package_list: dict[str, list[str]]
    #: ``Build-Depends`` and ``Build-Depends-Arch``, joined; never
    #: ``Build-Depends-Indep``: Launchpad builds arch-only on a partial
    #: architecture (ticket 13, amendment point 5).
    build_depends: str

    def allows(self, architecture: str, binary: str | None = None) -> bool:
        """Whether ``binary`` (else the source) is built on
        ``architecture``: its ``Package-List`` entry, else the
        ``Architecture:`` field (ticket 13, amendment point 3); ``all``
        alone is built elsewhere."""
        wildcards = self.package_list.get(binary) if binary else None
        return any(matches_wildcard(architecture, w) for w in wildcards or self.architecture)


class SourceIndex:
    """Every version of every source the release and -proposed pockets hold."""

    def __init__(self, stanzas: list[SourceStanza]) -> None:
        self._by_name: dict[str, list[SourceStanza]] = {}
        for s in stanzas:
            self._by_name.setdefault(s.name, []).append(s)

    @classmethod
    def parse(cls, *, release: Iterable[bytes], proposed: Iterable[bytes]) -> SourceIndex:
        stanzas = []
        for pocket, indexes in (("release", release), ("proposed", proposed)):
            for data in indexes:
                for p in _paragraphs(data):
                    build = [p.get(f, "").strip() for f in ("Build-Depends", "Build-Depends-Arch")]
                    stanzas.append(
                        SourceStanza(
                            name=p["Package"],
                            version=p["Version"],
                            pocket=pocket,  # type: ignore[arg-type]
                            architecture=p.get("Architecture", "").split(),
                            package_list=_package_list(p.get("Package-List", "")),
                            build_depends=", ".join(b for b in build if b),
                        )
                    )
        return cls(stanzas)

    def get(self, name: str, version: str) -> SourceStanza | None:
        """That version of ``name``, from -proposed first."""
        found = [s for s in self._by_name.get(name, []) if s.version == version]
        found.sort(key=lambda s: s.pocket != "proposed")
        return found[0] if found else None


class ArchiveLookupFailedError(LookupFailedError):
    """An archive index could not be read: nothing is known of that architecture."""

    #: The architecture whose indexes failed, or ``sources`` for the
    #: ``Sources`` indexes; set by ``Archive`` as it keeps the failure.
    architecture: str | None = None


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
        self._source_index: SourceIndex | ArchiveLookupFailedError | None = None

    def index(self, architecture: str) -> ArchiveIndex:
        found = self._indexes.get(architecture)
        if found is None:
            try:
                found = self._read(architecture)
            except ArchiveLookupFailedError as exc:
                exc.architecture = architecture
                found = exc
            self._indexes[architecture] = found
        if isinstance(found, ArchiveLookupFailedError):
            raise found
        return found

    def failed(self) -> list[str]:
        """The architectures whose indexes could not be read, and
        ``sources`` if the ``Sources`` indexes could not: each is one failed
        read on the run."""
        failed = sorted(
            a for a, i in self._indexes.items() if isinstance(i, ArchiveLookupFailedError)
        )
        if isinstance(self._source_index, ArchiveLookupFailedError):
            failed.append("sources")
        return failed

    def _read(self, architecture: str) -> ArchiveIndex:
        base = ARCHIVE_URL if architecture in _ON_ARCHIVE else PORTS_URL
        release, proposed = (
            [
                self._download(f"{base}/dists/{pocket}/{c}/binary-{architecture}/Packages.xz")
                for c in COMPONENTS
            ]
            for pocket in (self._series, f"{self._series}-proposed")
        )
        sources = self._proposed_sources()
        try:
            return ArchiveIndex.parse(
                architecture, release=release, proposed=proposed, proposed_sources=sources
            )
        except (KeyError, ValueError) as exc:
            raise ArchiveLookupFailedError(
                f"the {architecture} indexes do not parse: {exc!r}"
            ) from exc

    def sources(self) -> SourceIndex:
        """The ``Sources`` indexes of both pockets, read once per run."""
        if self._source_index is None:
            try:
                release = [
                    self._download(f"{ARCHIVE_URL}/dists/{self._series}/{c}/source/Sources.xz")
                    for c in COMPONENTS
                ]
                self._source_index = SourceIndex.parse(
                    release=release, proposed=self._proposed_sources()
                )
            except ArchiveLookupFailedError as exc:
                self._source_index = exc
            except (KeyError, ValueError) as exc:
                self._source_index = ArchiveLookupFailedError(
                    f"the Sources indexes do not parse: {exc!r}"
                )
        if isinstance(self._source_index, ArchiveLookupFailedError):
            self._source_index.architecture = "sources"
            raise self._source_index
        return self._source_index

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
                stream = lzma.LZMADecompressor()
                data = stream.decompress(response.read())
            if not stream.eof:
                # Retried, like any compressed stream that ends early (fetch).
                raise EOFError(f"{url}: compressed stream ended early")
            return data

        try:
            return fetch.retrying(attempt, what=url, sleep=self._sleep)
        except fetch.FetchError as exc:
            raise ArchiveLookupFailedError(str(exc)) from exc


def _kept_on(alt: _Relation, architecture: str) -> bool:
    """Whether a build-dependency alternative applies on ``architecture``
    with no build profile active (ticket 13, amendment point 5): its
    ``[arch]`` list allows it, and one of its ``<profile>`` formulas holds,
    each term true only when negated (``<!nocheck>``)."""
    arches = alt.get("arch")
    if arches:
        positive = [a for a in arches if a.enabled]
        if positive and not any(matches_wildcard(architecture, a.arch) for a in positive):
            return False
        negative = [a for a in arches if not a.enabled]
        if any(matches_wildcard(architecture, a.arch) for a in negative):
            return False
    formulas = alt.get("restrictions")
    if formulas:
        return any(all(not term.enabled for term in formula) for formula in formulas)
    return True


def clauses_on(relations: str, architecture: str) -> list[str]:
    """Each clause of ``relations`` that applies on ``architecture``, its
    alternatives that do not dropped, written without restrictions."""
    result = []
    for clause in _relations(relations):
        kept: list[_Relation] = [
            {**a, "arch": None, "restrictions": None} for a in clause if _kept_on(a, architecture)
        ]
        if kept:
            result.append(deb822.PkgRelation.str([kept]))
    return result


def closure(
    source: str,
    version: str,
    binaries: list[str],
    *,
    architecture: str,
    partial: ArchiveIndex,
    other: ArchiveIndex,
    sources: SourceIndex,
) -> list[str]:
    """The other sources that building ``source`` ``version`` on the
    partial ``architecture`` would also need, sorted (ticket 13): its
    build-dependencies, and the Pre-Depends and Depends of ``binaries``
    read from ``other`` (amd64), recursively. A clause met in the release
    or -proposed pocket of ``partial`` needs nothing; another is followed
    to the source of its first binary on ``other``, each version of a
    source read once. A cycle ends where it started; a clause nothing on
    ``other`` meets is not followed."""
    found: set[str] = set()
    built: set[tuple[str, str]] = set()
    read: set[tuple[str, str, str]] = set()
    todo = [(source, version, list(binaries))]
    while todo:
        src, ver, bins = todo.pop()
        clauses = []
        if (src, ver) not in built:
            built.add((src, ver))
            stanza = sources.get(src, ver)
            if stanza is not None:
                clauses += clauses_on(stanza.build_depends, architecture)
        for b in bins:
            if (src, ver, b) in read:
                continue
            read.add((src, ver, b))
            clauses += clauses_on(other.binary_depends(b, src, ver) or "", architecture)
        for clause in clauses:
            if any(r.where in ("release", "proposed") for r in partial.resolve(clause)):
                continue
            providers = other.providers(clause)
            if not providers:
                continue
            p = providers[0]
            # A binary of the source itself is built with it: only its
            # runtime dependencies are read.
            if p.source != source:
                found.add(p.source)
            todo.append((p.source, p.source_version, [p.binary]))
    return sorted(found)
