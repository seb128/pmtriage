.PHONY: all test lint fmt clean

all: lint test

test:
	python3 -m pytest tests/ -q

lint:
	ruff check src/ scripts/ tests/ pmtriage

fmt:
	ruff format src/ scripts/ tests/ pmtriage

# Removes the disposable working set only. corpus/ is committed
# fixture data and is never touched here.
clean:
	rm -rf reports/* data/*.tmp
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache
