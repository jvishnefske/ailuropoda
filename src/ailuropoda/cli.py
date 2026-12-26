"""Command line front end: ``ailuropoda schema.proto -I include_dir --output-dir out``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .cgen import KEY_MODES, generate
from .frontend import PROTO_DIR, Defaults, load_proto_files, load_schema
from .schema import SchemaError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ailuropoda",
        description="Generate C structs and TinyCBOR encode/decode functions from protobuf schemas.",
    )
    parser.add_argument("proto_files", nargs="*", type=Path, metavar="FILE.proto", help="schema files")
    parser.add_argument(
        "-I",
        "--proto-path",
        action="append",
        default=[],
        type=Path,
        metavar="DIR",
        help="directory to search for imports (repeatable); the directory of each input file is implied",
    )
    parser.add_argument("-o", "--output-dir", type=Path, default=Path("generated_cbor"), help="default: %(default)s")
    parser.add_argument(
        "--keys",
        choices=KEY_MODES,
        default="number",
        help="CBOR map keys: protobuf field numbers (default), field names, or JSON names",
    )
    parser.add_argument("--default-max-length", type=int, metavar="N", help="bound for strings without an option")
    parser.add_argument("--default-max-size", type=int, metavar="N", help="bound for bytes without an option")
    parser.add_argument(
        "--default-max-count", type=int, metavar="N", help="bound for repeated and map fields without an option"
    )
    parser.add_argument("--protoc", metavar="PATH", help="protobuf compiler to run (default: see README)")
    parser.add_argument(
        "--descriptor-set",
        type=Path,
        metavar="FILE",
        help="read a FileDescriptorSet (protoc --include_imports --descriptor_set_out) instead of running protoc; "
        "positional arguments then name the files in the set to generate (default: those no other file imports)",
    )
    parser.add_argument("--no-cmake", action="store_true", help="do not write CMakeLists.txt")
    parser.add_argument(
        "--print-proto-path",
        action="store_true",
        help="print the directory that contains ailuropoda.proto and exit",
    )
    parser.add_argument("--version", action="version", version=f"ailuropoda {__version__}")
    return parser


def _resolve_input_file(path: Path, label: str) -> Path:
    """Resolve ``path`` and verify it does not traverse outside its base directory."""
    if ".." in path.parts:
        raise SchemaError(f"{label} path must not contain '..': {path}")
    base = (path.parent if path.is_absolute() else Path.cwd()).resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(base):
        raise SchemaError(f"{label} escapes allowed directory: {path}")
    if not resolved.is_file():
        raise SchemaError(f"{label} not found: {path}")
    return resolved


def write_outputs(outputs: dict[str, str], output_dir: Path) -> None:
    root = output_dir.resolve()
    for name, content in outputs.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise SchemaError(f"output path escapes output directory: {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.print_proto_path:
        print(PROTO_DIR)
        return 0
    defaults = Defaults(args.default_max_length, args.default_max_size, args.default_max_count)
    try:
        if args.descriptor_set is not None:
            descriptor_set = _resolve_input_file(args.descriptor_set, "descriptor set")
            requested = [path.as_posix() for path in args.proto_files] or None
            schema = load_schema(descriptor_set.read_bytes(), requested, defaults, generate_imports=True)
        elif args.proto_files:
            schema = load_proto_files(args.proto_files, args.proto_path, defaults, args.protoc)
        else:
            parser.error("no input: give at least one .proto file or --descriptor-set")
        outputs = generate(schema, args.keys, cmake=not args.no_cmake)
        write_outputs(outputs, args.output_dir)
    except SchemaError as exc:
        print(f"ailuropoda: error: {exc}", file=sys.stderr)
        return 1
    print(f"ailuropoda: wrote {len(outputs)} files to {args.output_dir}", file=sys.stderr)
    return 0
