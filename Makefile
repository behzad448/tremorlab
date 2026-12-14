PY ?= python3
SESSIONS ?= sessions

.PHONY: install test lint format smoke gui-sim capture clean

install:
	uv sync --extra dev || pip install -e ".[dev]"

test:
	$(PY) -m pytest

lint:
	ruff check . && ruff format --check .

format:
	ruff format . && ruff check --fix .

# Simulator + headless recorder for 20 s; asserts six sensor IDs at >= 95 Hz in the Parquet file.
smoke:
	$(PY) tools/smoke.py --seconds 20 --sessions $(SESSIONS)

gui-sim:
	$(PY) -m tremorlab.cli gui --simulate pd_rest_tremor --sessions $(SESSIONS)

capture:
	$(PY) -m tremorlab.cli capture --raw --seconds 10

clean:
	rm -rf build dist .pytest_cache .ruff_cache captures/*.bin captures/*.hex
	find . -name __pycache__ -type d -exec rm -rf {} +
