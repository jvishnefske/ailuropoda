# ailuropoda design

## Purpose

ailuropoda generates C code that encodes and decodes protobuf-defined
messages as CBOR with TinyCBOR, for targets that want fixed-size structs and
no allocator. The schema language is protobuf; the wire format is CBOR. The
mapping between the two is specified in [docs/mapping.md](docs/mapping.md).

Up to 0.2 the tool parsed C headers with pycparser. That front end was
removed in 1.0: a C header cannot express presence, field identity, bounds
or schema evolution, and mapping it onto the same intermediate representation
would have kept a second, weaker input path alive.

## Architecture

```
 .proto files                         protoc --ailuropoda_out
      |                                        |
      v                                        v
  protoc (PATH or grpcio-tools)        CodeGeneratorRequest
      |  FileDescriptorSet                     |
      +--------------------+-------------------+
                           v
                 frontend.py: descriptor pool -> schema IR
                 (options, presence, bounds, recursion check)
                           |
                           v
                 schema.py: Schema / File / Message / Field / TypeRef
                           |
                           v
                 cgen.py + templates/*.jinja  ->  <name>.cbor.h/.c, CMakeLists.txt
                 runtime/ailuropoda_cbor.h/.c ->  copied unchanged
```

| Module | Responsibility |
|---|---|
| `frontend.py` | Runs protoc; loads the descriptor set into a private `DescriptorPool` so the protobuf runtime resolves syntax and editions features; reads `(ailuropoda.field)` and `(nanopb)` options; builds the IR; rejects unbounded fields, recursion and unsupported well-known types |
| `schema.py` | The IR: plain dataclasses with no protobuf dependency. `Kind` (11 value kinds) and `Cardinality` (singular, optional, required, repeated, map, oneof) are the only things the back end switches on |
| `cgen.py` | IR to C: struct layout, `init_`/`encode_`/`decode_` bodies, key order for the chosen key mode. Jinja templates provide the file skeletons |
| `runtime/` | Hand-written C helpers shared by all generated code: checked integer/float/string decoding, shortest-form float encoding, UTF-8 validation, map key ordering |
| `cli.py`, `plugin.py` | The two entry points; both call `load_schema` and `generate` |

Design decisions:

- **protoc does the parsing.** No `.proto` grammar is implemented here.
  Imports, scoping, proto2/proto3/editions semantics, `map` desugaring and
  option parsing are protoc's; the tool works from descriptors only.
- **Field numbers as map keys** by default: the same identity protobuf uses,
  compact and stable under renames. Text keys are an option.
- **Deterministic output** (RFC 8949 section 4.2.1) by construction: field
  order is fixed at generation time, map entries are selected in key order
  at run time, numbers use their shortest form.
- **Lenient, bounded decoding**: any key order and unknown keys are accepted;
  every write into the struct is bounds-checked first; errors are returned as
  `CborError`, never by truncating.
- **No hidden state**: generated code and runtime have no globals, no
  allocation and no I/O.

## Requirements

Status "verified" means the named tests pass in CI.

### Front end

| ID | Requirement | Verified by |
|---|---|---|
| FE-01 | Schema comes from `.proto` files compiled by protoc (PATH or grpcio-tools) | `test_frontend.py::test_bundled_grpcio_tools_compiler_produces_the_same_schema`, `test_find_protoc_*` |
| FE-02 | Imports, packages and nested types resolve to prefixed C names | `test_package_and_nesting_become_c_name_prefixes`, `test_imported_types_are_resolved_across_files` |
| FE-03 | proto2, proto3 and edition 2023 presence rules | `test_proto3_presence`, `test_proto2_required_optional_and_defaults`, `test_editions_features_decide_presence` |
| FE-04 | repeated, map, oneof, groups, reserved | `test_repeated_fields_*`, `test_map_fields_*`, `test_oneof_members`, `test_proto2_group_is_a_nested_message`, `test_reserved_fields_are_ignored` |
| FE-05 | Capacities from `(ailuropoda.field)`, `(nanopb)` or defaults; none is an error | `test_capacities_come_from_field_options`, `test_nanopb_options_are_accepted`, `test_unbounded_field_is_rejected`, `test_misused_option_is_rejected` |
| FE-06 | Recursive types are rejected with the cycle | `test_directly_recursive_message_is_rejected`, `test_mutually_recursive_messages_are_rejected`, `test_recursion_through_oneof_is_rejected` |
| FE-07 | Well-known types: structural mapping or clear rejection | `test_well_known_timestamp_is_a_plain_message`, `test_remaining_well_known_types_*`, `test_unsupported_well_known_type_is_rejected` |
| FE-08 | Name collisions are errors, not miscompiles | `test_colliding_c_identifiers_are_rejected`, `test_cgen.py::test_member_name_collisions_are_rejected` |

### Generated code

| ID | Requirement | Verified by |
|---|---|---|
| GC-01 | Compiles as C99 with `-Wall -Wextra -Werror -Wpedantic -Wshadow -Wconversion`; headers compile as C++ | every integration test (`tests/cbuild.py`), `test_c_api.py::test_generated_headers_compile_as_cpp`, `test_generated_code_compiles_without_sanitizers_at_o2` |
| GC-02 | Encode then decode returns the same value for every field kind | `tests/integration/c/test_api.c`, `test_roundtrip.py::test_sample_round_trips_through_c` |
| GC-03 | Bytes match an independent implementation in both directions | `test_golden_bytes_*`, `test_sample_round_trips_through_c` (cbor2 and `tests/model.py`) |
| GC-04 | Deterministic encoding: sorted keys, shortest integers and floats | `test_shortest_float_form_*`, `GOLDEN` map cases, `test_non_shortest_integer_encodings_are_normalised` |
| GC-05 | Unknown keys are skipped | `test_unknown_keys_of_any_type_are_skipped`, `test_unknown_text_keys_are_skipped_with_name_keys` |
| GC-06 | Missing required fields, duplicates, wrong types and out-of-range values are errors | `test_invalid_input_is_rejected`, `test_malformed_bytes_are_rejected` |
| GC-07 | Oversized input is rejected and never overflows; truncated input is rejected | `test_invalid_input_is_rejected`, `test_every_truncation_of_a_valid_message_is_rejected`, all run under ASan/UBSan |
| GC-08 | Encoder reports a short buffer and invalid struct contents | `test_encoder_reports_a_buffer_that_is_too_small`, `test_api.c` |
| GC-09 | No crash or undefined behaviour on arbitrary input | `test_fuzz.py` (hypothesis: valid messages, mutated bytes, random bytes) |
| GC-10 | Field-name and JSON-name key modes | `test_sample_round_trips_through_c[name/json]`, `test_golden_bytes_with_name_and_json_keys` |
| GC-11 | proto2 defaults are applied by `init_` and by decoding | `test_api.c::test_proto2_defaults_and_required`, `test_cgen.py::test_proto2_defaults_are_assigned_in_init` |

### Interfaces and packaging

| ID | Requirement | Verified by |
|---|---|---|
| IF-01 | `ailuropoda FILE.proto -I DIR --output-dir DIR`; exit status 1 with a message on schema errors | `test_cli.py` |
| IF-02 | Works as a protoc plugin with real protoc | `test_plugin.py::test_protoc_runs_the_plugin*`, `test_protoc_reports_plugin_errors` |
| IF-03 | Generated `CMakeLists.txt` builds a linkable library | `test_c_api.py::test_generated_cmake_project_builds_and_runs` |
| IF-04 | The installed wheel contains templates, runtime and `ailuropoda.proto` and both entry points work | CI job Package (`scripts/package-smoke.sh`) |
| IF-05 | The README example is real | `test_c_api.py::test_readme_example_builds_and_prints_the_documented_output` |

### Non-functional

- Python 3.9 or later; generated code is C99 and needs only TinyCBOR.
- Line and branch coverage of the Python package is gated in CI
  (`COVERAGE_FLOOR` in the Makefile).
- Tool versions are pinned: `flake.lock` for the Nix dev shell,
  `requirements-ci.txt` (with wheel hashes) for the pip-based CI jobs,
  `uv.lock` for Python dependencies, commit SHAs for actions.

## Known limits

See [docs/mapping.md, section 8](docs/mapping.md#8-not-supported). The ones
most likely to matter: no recursive types, unknown enum numbers are rejected,
unknown fields are dropped rather than preserved. CI runs Python 3.9 (the
Package job, generation only) and 3.13 (the Nix shell, full test suite).
