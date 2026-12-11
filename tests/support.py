"""Paths shared by the test modules."""

from pathlib import Path

PROTOS = Path(__file__).parent / "protos"
SCHEMA_FILES = ["kitchen.proto", "legacy.proto", "editions.proto", "nano_user.proto"]
