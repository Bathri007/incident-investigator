# Incident Investigator - common tasks.
# The recipes are one-line calls into Python scripts so they behave the same on
# Windows, Linux and macOS. Run `make help` to see them all.

PY := uv run python
SCENARIO ?=

.PHONY: help setup up down status inject reset reset-all alerts scenarios test lint scan

help:
	@echo "make setup                    Install Python deps and the pre-commit hooks"
	@echo "make up                       Create the kind cluster and install everything"
	@echo "make status                   Show pods and cluster memory use"
	@echo "make down                     Delete the kind cluster"
	@echo "make scenarios                List fault scenarios"
	@echo "make inject SCENARIO=<id>     Inject a fault and wait for its alert"
	@echo "make reset SCENARIO=<id>      Remove a fault"
	@echo "make reset-all                Remove every fault"
	@echo "make alerts                   List firing alerts"
	@echo "make test                     Run the test suite"
	@echo "make lint                     Run ruff"
	@echo "make scan                     Scan the repo and git history for secrets"

setup:
	uv sync
	pre-commit install

up:
	$(PY) -m scripts.cluster up

status:
	$(PY) -m scripts.cluster status

down:
	$(PY) -m scripts.cluster down

scenarios:
	$(PY) -m scripts.chaos list

inject:
	$(PY) -m scripts.chaos inject $(SCENARIO)

reset:
	$(PY) -m scripts.chaos reset $(SCENARIO)

reset-all:
	$(PY) -m scripts.chaos reset --all

alerts:
	$(PY) -m scripts.chaos alerts

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .

scan:
	gitleaks git --verbose --redact .
