.PHONY: all test lint typecheck fmt clean

all: lint typecheck test

test:
	python3 -m pytest tests/ -q

lint:
	ruff check src/ tests/ pmtriage

# Configured in pyproject.toml ([tool.mypy]): src/pmtriage only.
typecheck:
	mypy

fmt:
	ruff format src/ tests/ pmtriage

# Removes caches only; the state store lives outside the project.
clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache
