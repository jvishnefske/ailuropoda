# Changelog

All notable changes to this project are documented in this file. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the
project uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - unreleased

The schema input is now protobuf. This release is not compatible with 0.x in
its input, its command line, the generated API or the encoded bytes.

### Changed (breaking)

- Input is one or more `.proto` files (proto2, proto3 or editions) compiled
  by `protoc`, instead of a C header parsed with pycparser. The C structs and
  enums are generated; they are no longer written by the user.
- Output is `<name>.cbor.h` / `<name>.cbor.c` per proto file plus the runtime
  `ailuropoda_cbor.h` / `ailuropoda_cbor.c`, instead of `cbor_generated.h/.c`.
- Generated functions are `init_T`, `encode_T`, `decode_T` on typedef names
  prefixed with the protobuf package, and return `CborError` instead of `bool`.
- CBOR map keys are protobuf field numbers by default (`--keys name` and
  `--keys json` select text keys). Output is deterministic (RFC 8949 section
  4.2.1): sorted keys, shortest integer and floating point forms. Fields
  without presence are omitted when zero.
- Decoders no longer print debug output, skip unknown keys of any type,
  reject duplicate keys, and report missing required fields.
- Generated code includes `<cbor.h>` (as set up by TinyCBOR's pkg-config
  file) instead of `"tinycbor/cbor.h"`; the generated `CMakeLists.txt` uses
  pkg-config or an existing `tinycbor` target and no longer downloads doctest.
- Requires Python 3.9 or later. Dependencies are now `protobuf`, `jinja2`
  and `grpcio-tools`; `pycparser` is no longer used.

### Added

- `protoc-gen-ailuropoda` protoc plugin (`protoc --ailuropoda_out=DIR`).
- `ailuropoda.proto` with the capacity options `max_length`, `max_size`,
  `max_count`, `max_key_length`; nanopb's equivalent options are accepted.
  `--default-max-length`, `--default-max-size`, `--default-max-count`.
- Support for every protobuf scalar type, `bytes`, enums, nested and imported
  messages, `optional`, proto2 `required` and defaults, `repeated`, `map`,
  `oneof`, groups, and the well-known types `Timestamp`, `Duration`,
  wrappers, `FieldMask` and `Empty`.
- Bounds checks in encoders and decoders; UTF-8 validation of strings.
- `--descriptor-set`, `--protoc`, `--no-cmake`, `--print-proto-path`.
- `docs/mapping.md`, the specification of the proto to C to CBOR mapping.
- Nix dev shell (`flake.nix`); CI gates for tests, coverage, format, lint
  and packaging.

### Removed

- The C-header front end and the `--cpp-path` / `--cpp-args` options.
- The doctest-based C++ test harness templates and `dependency.cmake`.

### Fixed

- The wheels published for 0.1.0, 0.2.0 and 0.2.1 did not contain the Jinja
  templates the generator loads. Templates, the runtime sources and
  `ailuropoda.proto` are now package data, and CI installs the built wheel
  and runs it.
- The README badge said MIT; the license is and was BSD 3-Clause.

## [0.2.1] - 2025-06-30

- Last release of the C-header generator: `encode_X` / `decode_X` for the
  structs found in a C header.
