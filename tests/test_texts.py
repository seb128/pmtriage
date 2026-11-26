"""Bug texts are template files (build plan, backlog 2026-11-20): every
template renders from the example values its header names, and a value
missing or passed but never placed fails."""

import pytest

from pmtriage import texts


def test_every_template_renders_from_its_header_examples():
    names = texts.template_names()
    assert "leftover_binary.title" in names and "leftover_binary.body" in names
    for name in names:
        examples = texts.examples(name)
        assert examples, f"{name} names no placeholder"
        rendered = texts.render(name, **examples)
        assert "$" not in rendered.replace("$ ", ""), name
        assert not rendered.startswith("#"), name


def test_a_missing_value_fails():
    examples = texts.examples("leftover_binary.title")
    examples.pop(next(iter(examples)))
    with pytest.raises(KeyError):
        texts.render("leftover_binary.title", **examples)


def test_a_value_never_placed_fails():
    examples = texts.examples("leftover_binary.title")
    with pytest.raises(ValueError, match="unused"):
        texts.render("leftover_binary.title", **examples, stray="x")
