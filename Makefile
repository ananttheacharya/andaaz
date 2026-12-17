.PHONY: setup test lint validate spikes-help

setup:            ## install all workspace packages + dev tools
	uv sync --all-packages

test:             ## unit tests (metrology, quantities, schemas)
	uv run pytest

lint:
	uv run ruff check .

validate:         ## validate JSON schemas, example graph and seed catalogs
	uv run python tools/cli.py validate

spikes-help:
	@cat spikes/README.md
