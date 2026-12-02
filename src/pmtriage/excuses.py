"""Download and parse britney's ``update_excuses.yaml``, once per run."""

from __future__ import annotations

import datetime
import lzma
import os
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

import yaml

from . import facts, fetch

EXCUSES_URL = "https://ubuntu-archive-team.ubuntu.com/proposed-migration/update_excuses.yaml"
TIMEOUT_S = 120


@dataclass(frozen=True)
class Excuses:
    generated_date: datetime.datetime
    packages: list[facts.PackageFacts]


class ExcusesError(RuntimeError):
    """The excuses file could not be read or does not have the expected shape."""


def parse(path: str) -> Excuses:
    """Parse a plain (decompressed) excuses file into typed package facts."""
    try:
        with open(path, "rb") as handle:
            data = yaml.load(handle, Loader=yaml.CSafeLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise ExcusesError(f"{path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("sources"), list):
        raise ExcusesError(f"{path}: not an excuses file")
    generated = data.get("generated-date")
    if isinstance(generated, str):
        try:
            generated = datetime.datetime.fromisoformat(generated)
        except ValueError as exc:
            raise ExcusesError(f"{path}: {exc}") from exc
    if not isinstance(generated, datetime.datetime):
        raise ExcusesError(f"{path}: no generated-date")
    packages = [
        facts.from_excuse(entry)
        for entry in data["sources"]
        if isinstance(entry, dict) and entry.get("source") and entry.get("new-version")
    ]
    return Excuses(generated_date=generated, packages=packages)


def download(
    dest: str,
    url: str = EXCUSES_URL,
    timeout: float = TIMEOUT_S,
    sleep: Callable[[float], object] = time.sleep,
) -> str:
    """Download the xz-compressed excuses and write them decompressed to ``dest``.

    The whole transfer is retried, so a connection dropped halfway is retried too.
    """
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    tmp = dest + ".tmp"

    def attempt() -> None:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            with lzma.open(response, "rb") as src, open(tmp, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)

    try:
        fetch.retrying(attempt, what="the excuses", sleep=sleep)
    except fetch.FetchError:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    os.replace(tmp, dest)
    return dest
