"""Bug titles and bodies: one template file per text, ``<case>.title.txt``
and ``<case>.body.txt``, filled with ``string.Template``.

The code computes every value, lists included (one preformatted
placeholder each); a template only places them, so the wording can be
reviewed without reading Python. A file starts with ``#`` lines naming each
placeholder with an example value (``# name: example``, ``\\n`` for a line
break), stripped on load. A value missing raises ``KeyError``; a value
passed but never placed raises ``ValueError``.
"""

from __future__ import annotations

from pathlib import Path
from string import Template

_DIR = Path(__file__).parent
_SUFFIX = ".txt"


def template_names() -> list[str]:
    return sorted(p.name.removesuffix(_SUFFIX) for p in _DIR.glob(f"*{_SUFFIX}"))


def _split(name: str) -> tuple[list[str], str]:
    text = (_DIR / f"{name}{_SUFFIX}").read_text()
    lines = text.splitlines(keepends=True)
    header = []
    while lines and lines[0].startswith("#"):
        header.append(lines.pop(0))
    return header, "".join(lines)


def examples(name: str) -> dict[str, str]:
    """The example value of each placeholder, from the template's header."""
    result = {}
    for line in _split(name)[0]:
        key, sep, value = line.removeprefix("#").strip().partition(":")
        if sep:
            result[key.strip()] = value.strip().replace("\\n", "\n")
    return result


def render(name: str, **values: str) -> str:
    template = Template(_split(name)[1])
    unused = set(values) - set(template.get_identifiers())
    if unused:
        raise ValueError(f"{name}: unused values {', '.join(sorted(unused))}")
    return template.substitute(values)
