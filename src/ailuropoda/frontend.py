"""Protobuf front end: FileDescriptorSet -> schema IR.

The ``.proto`` sources are never parsed here. ``protoc`` resolves imports,
packages, nested scopes, proto2/proto3 and editions features and hands over a
``FileDescriptorSet``; the descriptors are loaded into a private descriptor
pool so the protobuf runtime answers questions such as "does this field track
presence" for every syntax.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.descriptor import FieldDescriptor as FD

from .schema import (
    Cardinality,
    Enum,
    EnumValue,
    Field,
    File,
    Kind,
    Message,
    OneOf,
    Schema,
    SchemaError,
    TypeRef,
)

PROTO_DIR = Path(__file__).parent / "proto"

DESCRIPTOR_FILE = "google/protobuf/descriptor.proto"

# Well-known types that have no fixed-size C representation.
UNSUPPORTED_TYPES = {
    "google.protobuf.Any": "it carries an arbitrary protobuf-encoded message",
    "google.protobuf.Struct": "it is a dynamically typed, recursive value",
    "google.protobuf.Value": "it is a dynamically typed, recursive value",
    "google.protobuf.ListValue": "it is a dynamically typed, recursive value",
}
UNSUPPORTED_FILES = {"google/protobuf/any.proto", "google/protobuf/struct.proto"}

_SCALARS = {
    FD.TYPE_INT32: Kind.INT32,
    FD.TYPE_SINT32: Kind.INT32,
    FD.TYPE_SFIXED32: Kind.INT32,
    FD.TYPE_INT64: Kind.INT64,
    FD.TYPE_SINT64: Kind.INT64,
    FD.TYPE_SFIXED64: Kind.INT64,
    FD.TYPE_UINT32: Kind.UINT32,
    FD.TYPE_FIXED32: Kind.UINT32,
    FD.TYPE_UINT64: Kind.UINT64,
    FD.TYPE_FIXED64: Kind.UINT64,
    FD.TYPE_FLOAT: Kind.FLOAT,
    FD.TYPE_DOUBLE: Kind.DOUBLE,
    FD.TYPE_BOOL: Kind.BOOL,
    FD.TYPE_STRING: Kind.STRING,
    FD.TYPE_BYTES: Kind.BYTES,
}

_MAP_KEY_KINDS = {Kind.INT32, Kind.INT64, Kind.UINT32, Kind.UINT64, Kind.BOOL, Kind.STRING}


@dataclass(frozen=True)
class Defaults:
    """Capacities used for fields that carry no option in the schema."""

    max_length: int | None = None
    max_size: int | None = None
    max_count: int | None = None


NO_DEFAULTS = Defaults()


# ---------------------------------------------------------------------------
# Running protoc
# ---------------------------------------------------------------------------


def find_protoc(explicit: str | None = None) -> list[str]:
    """Return the command prefix for a protobuf compiler.

    Order: the explicit path, ``$AILUROPODA_PROTOC``, ``protoc`` on PATH, then
    the compiler bundled with the ``grpcio-tools`` package.
    """
    candidate = explicit or os.environ.get("AILUROPODA_PROTOC")
    if candidate:
        resolved = shutil.which(candidate)
        if resolved is None:
            raise SchemaError(f"protoc not found: {candidate}")
        return [resolved]
    on_path = shutil.which("protoc")
    if on_path:
        return [on_path]
    if importlib.util.find_spec("grpc_tools") is not None:
        return [sys.executable, "-m", "grpc_tools.protoc"]
    raise SchemaError("no protobuf compiler found: install protoc, install the grpcio-tools package, or pass --protoc")


def _bundled_include_dirs(command: list[str]) -> list[Path]:
    """grpcio-tools ships the well-known .proto files inside the package."""
    if command[-1] != "grpc_tools.protoc":
        return []
    spec = importlib.util.find_spec("grpc_tools")
    return [Path(spec.origin).parent / "_proto"]


def proto_file_name(path: Path, include_dirs: list[Path]) -> str:
    """The name protoc gives ``path``: relative to the first matching include dir."""
    resolved = path.resolve()
    for directory in include_dirs:
        try:
            return resolved.relative_to(directory.resolve()).as_posix()
        except ValueError:
            continue
    raise SchemaError(f"{path} is not inside any include directory")


def _validate_protoc_arg(value: str, label: str) -> str:
    """Reject leading '-' or '@' so protoc cannot treat a path as a flag or response file."""
    if value.startswith(("-", "@")):
        raise SchemaError(f"{label} must not start with '-' or '@': {value}")
    return value


def _resolve_include_dir(directory: Path) -> Path:
    _validate_protoc_arg(str(directory), "include directory")
    resolved = directory.resolve()
    if not resolved.is_dir():
        raise SchemaError(f"include directory not found: {directory}")
    return resolved


def compile_protos(
    proto_files: list[Path],
    include_dirs: list[Path],
    protoc: str | None = None,
) -> tuple[bytes, list[str]]:
    """Run protoc and return (serialized FileDescriptorSet, names of ``proto_files``).

    Each input file's directory is used as an include directory when no given
    one contains it, and the directory holding ``ailuropoda.proto`` is always
    searched last.
    """
    command = find_protoc(protoc)
    dirs = [_resolve_include_dir(d) for d in include_dirs]
    for path in proto_files:
        if not path.is_file():
            raise SchemaError(f"proto file not found: {path}")
        try:
            proto_file_name(path, dirs)
        except SchemaError:
            dirs.append(path.resolve().parent)
    names = [_validate_protoc_arg(proto_file_name(path, dirs), "proto file name") for path in proto_files]
    dirs += [PROTO_DIR.resolve(), *(d.resolve() for d in _bundled_include_dirs(command))]

    with tempfile.TemporaryDirectory(prefix="ailuropoda-") as tmp:
        out = Path(tmp) / "schema.binpb"
        argv = [*command]
        for directory in dirs:
            argv.extend(["-I", str(directory)])
        argv.extend(["--include_imports", f"--descriptor_set_out={out}", *names])
        result = subprocess.run(argv, capture_output=True, text=True, shell=False)
        if result.returncode != 0:
            raise SchemaError(f"protoc failed:\n{result.stderr.strip()}")
        return out.read_bytes(), names


# ---------------------------------------------------------------------------
# Descriptors -> IR
# ---------------------------------------------------------------------------


def c_identifier(full_name: str) -> str:
    return full_name.replace(".", "_")


def _is_repeated(fd) -> bool:
    value = getattr(fd, "is_repeated", None)
    return fd.label == FD.LABEL_REPEATED if value is None else value


def _is_required(fd) -> bool:
    value = getattr(fd, "is_required", None)
    return fd.label == FD.LABEL_REQUIRED if value is None else value


class _OptionReader:
    """Reads capacity options from ``(ailuropoda.field)`` and ``(nanopb)``.

    Options arrive as unknown fields of ``google.protobuf.FieldOptions``; they
    are re-parsed with a message class from the schema's own pool, where the
    extensions are known because the files that declare them were imported.
    """

    def __init__(self, pool):
        self._options_class = None
        self._extensions = []
        for name in ("ailuropoda.field", "nanopb"):
            try:
                self._extensions.append((name, pool.FindExtensionByName(name)))
            except KeyError:
                continue
        if self._extensions:
            descriptor = pool.FindMessageTypeByName("google.protobuf.FieldOptions")
            self._options_class = message_factory.GetMessageClass(descriptor)

    def read(self, fd) -> dict[str, int]:
        if self._options_class is None:
            return {}
        options = self._options_class.FromString(fd.GetOptions().SerializeToString())
        found: dict[str, int] = {}
        for name, extension in self._extensions:
            if not options.HasExtension(extension):
                continue
            value = options.Extensions[extension]
            known = {f.name for f in extension.message_type.fields}
            read = {
                key: getattr(value, key)
                for key in ("max_length", "max_size", "max_count", "max_key_length")
                if key in known and value.HasField(key)
            }
            if name == "nanopb":
                read = _translate_nanopb(fd, read)
            for key, number in read.items():
                found.setdefault(key, number)
        return found


def _translate_nanopb(fd, options: dict[str, int]) -> dict[str, int]:
    """nanopb's max_size on a string is the C array size, including the NUL."""
    translated = dict(options)
    if fd.type == FD.TYPE_STRING and "max_size" in translated:
        size = translated.pop("max_size")
        translated.setdefault("max_length", size - 1)
    elif fd.type != FD.TYPE_BYTES:
        translated.pop("max_size", None)
    if fd.type != FD.TYPE_STRING:
        translated.pop("max_length", None)
    if not _is_repeated(fd):
        translated.pop("max_count", None)
    return translated


def _is_options_file(file_proto) -> bool:
    """A file that only exists to declare custom options (ailuropoda.proto, nanopb.proto)."""
    return DESCRIPTOR_FILE in file_proto.dependency and any(
        e.extendee.startswith(".google.protobuf.") for e in file_proto.extension
    )


class _Builder:
    def __init__(self, descriptor_set: bytes, requested: list[str] | None, defaults: Defaults, generate_imports: bool):
        self.defaults = defaults
        self.generate_imports = generate_imports
        self.errors: list[str] = []
        self.field_failures: dict[str, list[str]] = {}
        self.schema = Schema()
        self.identifiers: dict[str, str] = {}
        self.descriptors = {}

        file_set = descriptor_pb2.FileDescriptorSet.FromString(descriptor_set)
        self.protos = {f.name: f for f in file_set.file}
        self.pool = descriptor_pool.DescriptorPool()
        try:
            for file_proto in file_set.file:
                self.pool.Add(file_proto)
        except TypeError as exc:
            raise SchemaError(f"invalid descriptor set: {exc}") from exc
        self.options = _OptionReader(self.pool)
        self.message_protos = {}
        for file_proto in file_set.file:
            prefix = f"{file_proto.package}." if file_proto.package else ""
            self._index_messages(prefix, file_proto.message_type)

        if requested is None:
            # the roots: schema files that no other file in the set imports
            imported = {d for p in self.protos.values() for d in p.dependency}
            requested = [n for n, p in self.protos.items() if n not in imported and self._is_schema_file(n, p, False)]
        for name in requested:
            if name not in self.protos:
                raise SchemaError(f"{name} is not in the descriptor set")
            if name in UNSUPPORTED_FILES or name == DESCRIPTOR_FILE:
                raise SchemaError(f"{name} cannot be generated: its types are not supported")
        self.requested = set(requested)
        self.order = self._schema_files(requested)

    def _index_messages(self, prefix: str, message_protos) -> None:
        for message_proto in message_protos:
            full_name = prefix + message_proto.name
            self.message_protos[full_name] = message_proto
            self._index_messages(f"{full_name}.", message_proto.nested_type)

    def _is_schema_file(self, name: str, file_proto, is_requested: bool) -> bool:
        if name == DESCRIPTOR_FILE or name in UNSUPPORTED_FILES:
            return False
        return is_requested or not _is_options_file(file_proto)

    def _schema_files(self, requested: list[str]) -> list[str]:
        """Requested files and their transitive imports, dependencies first."""
        order: list[str] = []
        seen: set[str] = set()

        def visit(name: str) -> None:
            if name in seen:
                return
            seen.add(name)
            file_proto = self.protos[name]
            for dependency in file_proto.dependency:
                visit(dependency)
            if self._is_schema_file(name, file_proto, name in self.requested):
                order.append(name)

        for name in requested:
            visit(name)
        return order

    def build(self) -> Schema:
        for name in self.order:
            self._declare_file(name)
        for name in self.order:
            for message in self.schema.files[name].messages:
                self._build_fields(message)
        self._drop_unused_failures()
        if self.errors:
            raise SchemaError("\n".join(self.errors))
        self._order_messages()
        return self.schema

    def _drop_unused_failures(self) -> None:
        """Tolerate unusable messages in imported files when nothing requested needs them.

        Importing ``google/protobuf/wrappers.proto`` for ``Int32Value`` must
        not fail because ``StringValue`` has no bound. Such messages are left
        out of the generated header and listed in ``File.omitted``.
        """
        needed: set[str] = set()
        stack = [m.full_name for m in self.schema.messages.values() if m.file in self.requested]
        while stack:
            name = stack.pop()
            if name not in needed:
                needed.add(name)
                stack += self.schema.messages[name].message_dependencies()

        dropped = dict(self.field_failures)
        for name in sorted(dropped):
            if name in needed:
                self.errors += dropped[name]
        changed = True
        while changed:
            changed = False
            for message in self.schema.messages.values():
                if message.full_name in dropped:
                    continue
                broken = [d for d in message.message_dependencies() if d in dropped]
                if broken:
                    dropped[message.full_name] = [f"depends on {broken[0]}"]
                    changed = True
        for name, reasons in dropped.items():
            message = self.schema.messages.pop(name)
            file = self.schema.files[message.file]
            file.messages.remove(message)
            file.omitted.append((name, "; ".join(reasons)))

    # -- pass 1: names ------------------------------------------------------

    def _claim(self, identifier: str, owner: str) -> None:
        other = self.identifiers.setdefault(identifier, owner)
        if other != owner:
            self.errors.append(f"C identifier {identifier} is produced by both {other} and {owner}")

    def _declare_file(self, name: str) -> None:
        descriptor = self.pool.FindFileByName(name)
        file_proto = self.protos[name]
        file = File(
            name=name,
            package=descriptor.package,
            dependencies=[d for d in file_proto.dependency if d in self.order],
            generate=self.generate_imports or name in self.requested,
        )
        self.schema.files[name] = file
        for enum in descriptor.enum_types_by_name.values():
            self._declare_enum(file, enum)
        for message in descriptor.message_types_by_name.values():
            self._declare_message(file, message)

    def _declare_enum(self, file: File, descriptor) -> None:
        c_name = c_identifier(descriptor.full_name)
        self._claim(c_name, descriptor.full_name)
        values = [EnumValue(v.name, v.number) for v in descriptor.values]
        for value in values:
            self._claim(f"{c_name}_{value.name}", f"{descriptor.full_name}.{value.name}")
        enum = Enum(descriptor.full_name, c_name, file.name, values)
        file.enums.append(enum)
        self.schema.enums[enum.full_name] = enum

    def _declare_message(self, file: File, descriptor) -> None:
        if descriptor.GetOptions().map_entry:
            return
        c_name = c_identifier(descriptor.full_name)
        self._claim(c_name, descriptor.full_name)
        message = Message(descriptor.full_name, c_name, file.name)
        file.messages.append(message)
        self.schema.messages[message.full_name] = message
        self.descriptors[message.full_name] = descriptor
        for enum in descriptor.enum_types:
            self._declare_enum(file, enum)
        for nested in descriptor.nested_types:
            self._declare_message(file, nested)

    # -- pass 2: fields -----------------------------------------------------

    def _build_fields(self, message: Message) -> None:
        descriptor = self.descriptors[message.full_name]
        message_proto = self.message_protos[message.full_name]
        synthetic = {f.oneof_index for f in message_proto.field if f.proto3_optional}
        oneofs: dict[str, OneOf] = {}
        for index, oneof in enumerate(descriptor.oneofs):
            if index in synthetic:
                continue
            oneofs[oneof.name] = OneOf(oneof.name)
            for suffix in ("case", "NOT_SET"):
                self._claim(f"{message.c_name}_{oneof.name}_{suffix}", f"oneof {oneof.full_name}")
        for fd in descriptor.fields:
            try:
                field = self._build_field(fd, oneofs)
            except SchemaError as exc:
                self.field_failures.setdefault(message.full_name, []).append(f"{fd.full_name}: {exc}")
                continue
            message.fields.append(field)
            if field.oneof is not None:
                oneofs[field.oneof].fields.append(field)
                self._claim(f"{message.c_name}_{field.oneof}_{field.name}", f"oneof member {fd.full_name}")
        message.oneofs = list(oneofs.values())
        if descriptor.extension_ranges or descriptor.extensions:
            print(
                f"ailuropoda: warning: {message.full_name}: extensions are not part of the generated struct",
                file=sys.stderr,
            )

    def _value_type(self, fd, options: dict[str, int], length_key: str = "max_length") -> TypeRef:
        """Type of the value held by ``fd`` (the element type for repeated fields)."""
        if fd.type in (FD.TYPE_MESSAGE, FD.TYPE_GROUP):
            name = fd.message_type.full_name
            if name in UNSUPPORTED_TYPES:
                raise SchemaError(f"{name} is not supported: {UNSUPPORTED_TYPES[name]}")
            if name not in self.schema.messages:
                raise SchemaError(
                    f"message type {name} is declared in {fd.message_type.file.name}, which is not generated"
                )
            return TypeRef(Kind.MESSAGE, name)
        if fd.type == FD.TYPE_ENUM:
            name = fd.enum_type.full_name
            if name not in self.schema.enums:
                raise SchemaError(f"enum type {name} is declared in {fd.enum_type.file.name}, which is not generated")
            return TypeRef(Kind.ENUM, name)
        kind = _SCALARS[fd.type]
        if kind is Kind.STRING:
            length = options.get(length_key, options.get("max_length", self.defaults.max_length))
            if length is None:
                raise SchemaError(
                    "string has no bound: set [(ailuropoda.field).max_length = N] or pass --default-max-length"
                )
            if length < 1:
                raise SchemaError("max_length must be at least 1")
            return TypeRef(kind, max_length=length)
        if kind is Kind.BYTES:
            size = options.get("max_size", self.defaults.max_size)
            if size is None:
                raise SchemaError(
                    "bytes has no bound: set [(ailuropoda.field).max_size = N] or pass --default-max-size"
                )
            if size < 1:
                raise SchemaError("max_size must be at least 1")
            return TypeRef(kind, max_size=size)
        return TypeRef(kind)

    def _count(self, options: dict[str, int], what: str) -> int:
        count = options.get("max_count", self.defaults.max_count)
        if count is None:
            raise SchemaError(
                f"{what} has no bound: set [(ailuropoda.field).max_count = N] or pass --default-max-count"
            )
        if count < 1:
            raise SchemaError("max_count must be at least 1")
        return count

    def _build_field(self, fd, oneofs: dict[str, OneOf]) -> Field:
        options = self.options.read(fd)
        is_map = fd.type == FD.TYPE_MESSAGE and fd.message_type.GetOptions().map_entry
        common = {"name": fd.name, "number": fd.number, "json_name": fd.json_name}

        if is_map:
            key_fd = fd.message_type.fields_by_name["key"]
            value_fd = fd.message_type.fields_by_name["value"]
            key_type = self._value_type(key_fd, options, "max_key_length")
            value_type = self._value_type(value_fd, options)
            assert key_type.kind in _MAP_KEY_KINDS  # enforced by protoc
            self._check_options(options, [key_type, value_type], True)
            return Field(
                **common,
                cardinality=Cardinality.MAP,
                type=value_type,
                key_type=key_type,
                max_count=self._count(options, "map"),
            )

        value_type = self._value_type(fd, options)
        repeated = _is_repeated(fd)
        self._check_options(options, [value_type], repeated)
        if repeated:
            return Field(
                **common,
                cardinality=Cardinality.REPEATED,
                type=value_type,
                max_count=self._count(options, "repeated field"),
            )

        oneof = fd.containing_oneof
        if oneof is not None and oneof.name in oneofs:
            return Field(**common, cardinality=Cardinality.ONEOF, type=value_type, oneof=oneof.name)
        if _is_required(fd):
            cardinality = Cardinality.REQUIRED
        elif fd.has_presence:
            cardinality = Cardinality.OPTIONAL
        else:
            cardinality = Cardinality.SINGULAR
        return Field(**common, cardinality=cardinality, type=value_type, default=self._default(fd, value_type))

    @staticmethod
    def _check_options(options: dict[str, int], types: list[TypeRef], counted: bool) -> None:
        kinds = {t.kind for t in types}
        applicable = {
            "max_length": Kind.STRING in kinds,
            "max_size": Kind.BYTES in kinds,
            "max_count": counted,
            "max_key_length": len(types) == 2 and types[0].kind is Kind.STRING,
        }
        for key in options:
            if not applicable[key]:
                raise SchemaError(f"option {key} does not apply to this field")

    @staticmethod
    def _default(fd, value_type: TypeRef):
        """The value an absent field reads as, when it is not all-zero bytes."""
        if value_type.kind is Kind.MESSAGE:
            return None
        default = fd.default_value
        if value_type.kind is Kind.STRING:
            if len(default.encode()) > value_type.max_length:
                raise SchemaError(f"default value is longer than max_length = {value_type.max_length}")
            if "\0" in default:
                raise SchemaError("default value contains a NUL character")
        elif value_type.kind is Kind.BYTES:
            if len(default) > value_type.max_size:
                raise SchemaError(f"default value is longer than max_size = {value_type.max_size}")
        elif value_type.kind in (Kind.FLOAT, Kind.DOUBLE):
            return None if str(default) == "0.0" else default
        return default or None

    # -- pass 3: recursion and ordering -------------------------------------

    def _order_messages(self) -> None:
        """Reject recursive types and order each file's messages dependencies first."""
        done: set[str] = set()
        ordered: dict[str, list[Message]] = {name: [] for name in self.schema.files}

        def visit(name: str, path: list[str]) -> None:
            if name in done:
                return
            if name in path:
                cycle = " -> ".join([*path[path.index(name) :], name])
                raise SchemaError(
                    f"recursive message type: {cycle}. Recursive types have no fixed-size C representation"
                )
            message = self.schema.messages[name]
            for dependency in message.message_dependencies():
                visit(dependency, [*path, name])
            done.add(name)
            ordered[message.file].append(message)

        for message in list(self.schema.messages.values()):
            visit(message.full_name, [])
        for name, messages in ordered.items():
            self.schema.files[name].messages = messages


def load_schema(
    descriptor_set: bytes,
    requested: list[str] | None = None,
    defaults: Defaults = NO_DEFAULTS,
    generate_imports: bool = False,
) -> Schema:
    """Build the schema IR from a serialized ``FileDescriptorSet``.

    ``requested`` names the files to generate code for; ``None`` means the
    files of the set that no other file imports. Their imports are loaded as
    well and marked ``generate`` only with ``generate_imports`` (a protoc
    plugin must not: protoc tells it exactly which files to write).
    """
    return _Builder(descriptor_set, requested, defaults, generate_imports).build()


def load_proto_files(
    proto_files: list[Path],
    include_dirs: list[Path],
    defaults: Defaults = NO_DEFAULTS,
    protoc: str | None = None,
) -> Schema:
    """Compile ``proto_files`` with protoc and build the IR for them and their imports."""
    descriptor_set, names = compile_protos(proto_files, include_dirs, protoc)
    return load_schema(descriptor_set, names, defaults, generate_imports=True)
