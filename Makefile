.PHONY: all test lint fmt clean

all: lint test

test:
	python3 -m pytest tests/ -q

lint:
	ruff check scripts/ tests/ pmtriage

fmt:
	ruff format scripts/ tests/ pmtriage

clean:
	rm -rf reports/* data/*.tmp
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache
