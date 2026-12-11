"""Schema intermediate representation.

The front end (:mod:`ailuropoda.frontend`) turns protobuf descriptors into
these plain dataclasses; the C back end (:mod:`ailuropoda.cgen`) only reads
them. Nothing here depends on protobuf.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field


class SchemaError(Exception):
    """The schema cannot be mapped to fixed-size C types and CBOR."""


class Kind(enum.Enum):
    INT32 = "int32"
    INT64 = "int64"
    UINT32 = "uint32"
    UINT64 = "uint64"
    FLOAT = "float"
    DOUBLE = "double"
    BOOL = "bool"
    STRING = "string"
    BYTES = "bytes"
    ENUM = "enum"
    MESSAGE = "message"


class Cardinality(enum.Enum):
    SINGULAR = "singular"  # no presence: the zero value is not encoded
    OPTIONAL = "optional"  # explicit presence: has_<name> flag
    REQUIRED = "required"  # proto2 required / editions LEGACY_REQUIRED
    REPEATED = "repeated"
    MAP = "map"
    ONEOF = "oneof"  # member of a oneof


@dataclass(frozen=True)
class TypeRef:
    """The type of one value: a field, a repeated element, a map key or value."""

    kind: Kind
    type_name: str | None = None  # full protobuf name for ENUM and MESSAGE
    max_length: int | None = None  # STRING: bytes, without the NUL
    max_size: int | None = None  # BYTES


@dataclass
class Field:
    name: str
    number: int
    json_name: str
    cardinality: Cardinality
    type: TypeRef
    key_type: TypeRef | None = None  # MAP only
    max_count: int | None = None  # REPEATED and MAP
    oneof: str | None = None  # ONEOF only: name of the containing oneof
    default: int | float | bool | str | bytes | None = None  # non-zero default


@dataclass
class OneOf:
    name: str
    fields: list[Field] = field(default_factory=list)


@dataclass
class EnumValue:
    name: str
    number: int


@dataclass
class Enum:
    full_name: str
    c_name: str
    file: str
    values: list[EnumValue]


@dataclass
class Message:
    full_name: str
    c_name: str
    file: str
    fields: list[Field] = field(default_factory=list)
    oneofs: list[OneOf] = field(default_factory=list)

    def message_dependencies(self) -> list[str]:
        """Full names of the message types embedded by value, in field order."""
        return [f.type.type_name for f in self.fields if f.type.kind is Kind.MESSAGE]


@dataclass
class File:
    name: str  # as protoc knows it, e.g. "demo/person.proto"
    package: str
    dependencies: list[str]  # names of imported files that are part of the schema
    generate: bool  # False for imports that the caller did not ask to generate
    enums: list[Enum] = field(default_factory=list)
    messages: list[Message] = field(default_factory=list)  # dependencies first
    # (full name, reason) of messages left out of an imported file because
    # they cannot be generated and nothing that is generated uses them
    omitted: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Schema:
    files: dict[str, File] = field(default_factory=dict)
    messages: dict[str, Message] = field(default_factory=dict)
    enums: dict[str, Enum] = field(default_factory=dict)
