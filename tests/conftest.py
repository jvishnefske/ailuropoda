"""Shared fixtures: compile the test schemas with the real protoc."""

from __future__ import annotations

import pytest

from ailuropoda.frontend import NO_DEFAULTS, Defaults, compile_protos, load_proto_files, load_schema
from support import PROTOS, SCHEMA_FILES


@pytest.fixture(scope="session")
def schema():
    """IR for all test schemas and their imports."""
    return load_proto_files([PROTOS / name for name in SCHEMA_FILES], [PROTOS])


@pytest.fixture
def load(tmp_path):
    """Write .proto sources to a temporary directory, compile and load them.

    ``load({"a.proto": "..."}, "a.proto")`` returns the IR for a.proto.
    """

    def _load(sources: dict[str, str], *requested: str, defaults: Defaults = NO_DEFAULTS):
        for name, text in sources.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        requested = requested or tuple(sources)
        descriptor_set, names = compile_protos([tmp_path / n for n in requested], [tmp_path])
        return load_schema(descriptor_set, names, defaults)

    return _load
