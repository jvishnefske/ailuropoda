"""Session fixtures for the C integration tests (see cbuild.py)."""

from __future__ import annotations

import shutil

import pytest

from cbuild import Build, build_all


@pytest.fixture(scope="session")
def build(tmp_path_factory):
    """``build(keys)``: the generated code for all test schemas, compiled once per key mode."""
    builds: dict[str, Build] = {}

    def _build(keys: str = "number") -> Build:
        if keys not in builds:
            builds[keys] = build_all(keys, tmp_path_factory.mktemp(f"generated_{keys}"))
        return builds[keys]

    yield _build
    for item in builds.values():
        item.harness.close()


@pytest.fixture(scope="session")
def number_build(build) -> Build:
    return build("number")


def pytest_configure(config):
    for tool in ("gcc", "g++", "pkg-config", "cmake"):
        if shutil.which(tool) is None:
            raise pytest.UsageError(f"{tool} is required for the C integration tests (use `nix develop`)")
