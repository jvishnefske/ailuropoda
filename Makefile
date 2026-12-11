# Run inside the pinned tool environment: `nix develop -c make <target>`.
# COVERAGE_FLOOR is the measured coverage (lines and branches); it only moves up.
COVERAGE_FLOOR = 100

.PHONY: test coverage lint format format-check build example clean

test:
	python -m pytest

coverage:
	python -m pytest --cov=ailuropoda --cov-report=term-missing --cov-report=xml --cov-fail-under=$(COVERAGE_FLOOR)

lint:
	ruff check .
	shellcheck scripts/*.sh

format:
	ruff format .

format-check:
	ruff format --check .

build:
	python -m build --no-isolation

example:
	PYTHONPATH=src python -m ailuropoda examples/telemetry.proto --output-dir generated_cbor
	$(CC) -std=c99 -Wall -Wextra -Werror -Igenerated_cbor $$(pkg-config --cflags tinycbor) \
		examples/main.c generated_cbor/telemetry.cbor.c generated_cbor/ailuropoda_cbor.c \
		$$(pkg-config --libs tinycbor) -o generated_cbor/example
	./generated_cbor/example

clean:
	rm -rf .coverage coverage.xml htmlcov .pytest_cache .ruff_cache .hypothesis build dist generated_cbor src/*.egg-info
