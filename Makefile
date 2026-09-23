.PHONY: all test lint fmt clean corpus bless

all: lint test

test:
	python3 -m pytest tests/ -q

lint:
	ruff check scripts/ tests/ pmtriage

corpus:
	./pmtriage corpus

# Re-record the golden dispatch output after an intended behaviour change.
# Review the resulting diff before committing it.
bless:
	./pmtriage corpus --bless

fmt:
	ruff format scripts/ tests/ pmtriage

# Removes the disposable working set only. corpus/ is committed
# fixture data and is never touched here.
clean:
	rm -rf reports/* data/*.tmp
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache
