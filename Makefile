# Run inside the pinned tool environment: `nix develop -c make <target>`.
# COVERAGE_FLOOR is the measured coverage (lines and branches); it only moves up.
COVERAGE_FLOOR = 100

.PHONY: test coverage lint format format-check build example fuzz clean

test:
	python -m pytest

# Python: coverage.xml (Cobertura). C: the gcov-instrumented builds of the integration tests,
# kept under build/pytest, reported by gcovr as coverage-c.xml (SonarQube generic format), for
# the runtime, the example and the C integration test (a SonarCloud source: its C analyzer
# ignores sonar.tests, and a source missing from the report counts as wholly uncovered).
coverage:
	rm -rf build/pytest && mkdir -p build
	AILUROPODA_C_COVERAGE=1 python -m pytest --basetemp=build/pytest --cov=ailuropoda --cov-report=term-missing --cov-report=xml --cov-fail-under=$(COVERAGE_FLOOR)
	gcovr --root . --filter src/ailuropoda/runtime/ --filter examples/ --filter tests/integration/c/ --txt --sonarqube coverage-c.xml build/pytest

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

# libFuzzer + ASan/UBSan targets for the generated decoders (fuzz/README.md).
# Needs clang with libFuzzer and a TinyCBOR source tree: TINYCBOR_SRC=path.
FUZZ_SECONDS ?= 60
TINYCBOR_SRC ?= third_party/tinycbor
fuzz:
	python fuzz/targets.py --tinycbor $(TINYCBOR_SRC)
	for keys in number name; do \
		mkdir -p fuzz/work/decode_$$keys fuzz/artifacts && \
		./fuzz/build/fuzz_decode_$$keys -max_total_time=$(FUZZ_SECONDS) -timeout=25 \
			-artifact_prefix=fuzz/artifacts/decode_$$keys- \
			fuzz/work/decode_$$keys fuzz/corpus/decode_$$keys || exit 1; \
	done

clean:
	rm -rf .coverage coverage.xml coverage-c.xml htmlcov .pytest_cache .ruff_cache .hypothesis build dist generated_cbor src/*.egg-info fuzz/build fuzz/work fuzz/artifacts
