"""Every Launchpad read pmtriage makes, through one anonymous client.

Nothing here can write: the client is created with ``login_anonymously``.
A failed read raises ``LookupFailedError``; it is never turned into "found nothing".
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any, Protocol

from .model import Model

APP_NAME = "pmtriage"
SERVICE_ROOT = "production"
TIMEOUT_S = 60


class LookupFailedError(RuntimeError):
    """A Launchpad read failed."""


class BinaryPublication(Model):
    """One published binary package in -proposed on one architecture."""

    architecture: str
    source: str
    source_version: str
    binary_version: str


class Reader(Protocol):
    def devel_series(self) -> str: ...

    def proposed_binary_publications(self, series: str, binary: str) -> list[BinaryPublication]:
        """Published binaries named ``binary`` in ``<series>-proposed``."""
        ...


def _anonymous_client(cache_dir: str) -> Any:
    from launchpadlib.launchpad import Launchpad

    os.makedirs(cache_dir, exist_ok=True)
    return Launchpad.login_anonymously(
        APP_NAME, SERVICE_ROOT, cache_dir, version="devel", timeout=TIMEOUT_S
    )


class LaunchpadReader:
    """The real reader: anonymous launchpadlib, created on first use.

    ``connect`` returns the client; tests pass a stand-in for launchpadlib.
    """

    def __init__(
        self, cache_dir: str | None = None, connect: Callable[[], Any] | None = None
    ) -> None:
        cache = cache_dir or os.path.join(
            os.path.expanduser("~"), ".cache", "pmtriage", "launchpadlib"
        )
        self._connect = connect or (lambda: _anonymous_client(cache))
        self._lp: Any = None

    def _client(self) -> Any:
        if self._lp is None:
            try:
                self._lp = self._connect()
            except Exception as exc:
                raise LookupFailedError(f"could not connect to Launchpad: {exc}") from exc
        return self._lp

    def devel_series(self) -> str:
        try:
            return str(self._client().distributions["ubuntu"].current_series.name)
        except LookupFailedError:
            raise
        except Exception as exc:
            raise LookupFailedError(f"could not read the development series: {exc}") from exc

    def proposed_binary_publications(self, series: str, binary: str) -> list[BinaryPublication]:
        marker = f"/ubuntu/{series}/"
        try:
            archive = self._client().distributions["ubuntu"].main_archive
            pubs = archive.getPublishedBinaries(
                binary_name=binary, exact_match=True, pocket="Proposed", status="Published"
            )
            result = []
            for p in pubs:
                link = str(p.distro_arch_series_link)
                if marker not in link:
                    continue
                result.append(
                    BinaryPublication(
                        architecture=link.rstrip("/").rsplit("/", 1)[-1],
                        source=str(p.source_package_name),
                        source_version=str(p.source_package_version),
                        binary_version=str(p.binary_package_version),
                    )
                )
            return result
        except LookupFailedError:
            raise
        except Exception as exc:
            raise LookupFailedError(f"could not read publications of {binary}: {exc}") from exc
