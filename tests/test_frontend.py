"""Front end and IR: protobuf descriptors -> schema, including the error cases."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

from ailuropoda import frontend
from ailuropoda.frontend import Defaults, compile_protos, find_protoc, load_proto_files, load_schema
from ailuropoda.schema import Cardinality, Kind, SchemaError, TypeRef
from support import PROTOS

HEADER = 'syntax = "proto3";\nimport "ailuropoda.proto";\n'


def fields(schema, message):
    return {f.name: f for f in schema.messages[message].fields}


# -- scalars, names, files ----------------------------------------------------


def test_every_scalar_kind_maps_to_a_c_width(schema):
    kinds = {name: f.type.kind for name, f in fields(schema, "demo.Scalars").items()}
    assert kinds == {
        "f_int32": Kind.INT32,
        "f_sint32": Kind.INT32,
        "f_sfixed32": Kind.INT32,
        "f_int64": Kind.INT64,
        "f_sint64": Kind.INT64,
        "f_sfixed64": Kind.INT64,
        "f_uint32": Kind.UINT32,
        "f_fixed32": Kind.UINT32,
        "f_uint64": Kind.UINT64,
        "f_fixed64": Kind.UINT64,
        "f_float": Kind.FLOAT,
        "f_double": Kind.DOUBLE,
        "f_bool": Kind.BOOL,
        "f_string": Kind.STRING,
        "f_bytes": Kind.BYTES,
        "f_enum": Kind.ENUM,
        "f_far": Kind.INT32,
    }


def test_field_numbers_and_json_names_are_kept(schema):
    f = fields(schema, "demo.Scalars")
    assert (f["f_int32"].number, f["f_far"].number) == (1, 1000)
    assert f["f_int32"].json_name == "fInt32"


def test_capacities_come_from_field_options(schema):
    f = fields(schema, "demo.Scalars")
    assert f["f_string"].type == TypeRef(Kind.STRING, max_length=16)
    assert f["f_bytes"].type == TypeRef(Kind.BYTES, max_size=8)


def test_package_and_nesting_become_c_name_prefixes(schema):
    assert schema.messages["demo.Outer.Inner"].c_name == "demo_Outer_Inner"
    assert schema.enums["demo.Outer.Inner.Mode"].c_name == "demo_Outer_Inner_Mode"
    assert schema.messages["legacy.v1.Header"].c_name == "legacy_v1_Header"


def test_imported_types_are_resolved_across_files(schema):
    f = fields(schema, "demo.Optionals")
    assert f["o_point"].type == TypeRef(Kind.MESSAGE, "common.Point")
    assert f["o_enum"].type == TypeRef(Kind.ENUM, "common.Color")
    assert schema.messages["common.Point"].file == "common.proto"


def test_file_dependencies_exclude_option_only_imports(schema):
    assert schema.files["kitchen.proto"].dependencies == [
        "common.proto",
        "google/protobuf/duration.proto",
        "google/protobuf/timestamp.proto",
        "google/protobuf/wrappers.proto",
    ]
    assert "ailuropoda.proto" not in schema.files
    assert "nanopb.proto" not in schema.files
    assert "google/protobuf/descriptor.proto" not in schema.files


def test_enum_values_keep_numbers_including_negative_and_aliases(schema):
    color = schema.enums["common.Color"]
    assert [(v.name, v.number) for v in color.values][-1] == ("COLOR_NEGATIVE", -3)
    level = schema.enums["legacy.v1.Level"]
    assert [v.number for v in level.values] == [1, 2, 2]


def test_messages_are_ordered_dependencies_first(schema):
    names = [m.full_name for m in schema.files["kitchen.proto"].messages]
    assert names.index("demo.Outer.Inner") < names.index("demo.Outer")
    assert names.index("demo.Empty") < names.index("demo.Outer")
    assert names.index("demo.Choice") < names.index("demo.Outer")


def test_load_proto_files_generates_imports_too(schema):
    assert all(file.generate for file in schema.files.values())


def test_load_schema_marks_only_requested_files(load):
    schema = load(
        {
            "a.proto": 'syntax = "proto3"; import "b.proto"; message A { B b = 1; }',
            "b.proto": 'syntax = "proto3"; message B {}',
        },
        "a.proto",
    )
    assert {name: f.generate for name, f in schema.files.items()} == {"a.proto": True, "b.proto": False}
    assert schema.messages["A"].c_name == "A"  # no package: no prefix


def test_load_schema_without_request_generates_the_root_files(load, tmp_path):
    load({"a.proto": HEADER + 'import "b.proto"; message A { B b = 1; }', "b.proto": 'syntax = "proto3"; message B {}'})
    descriptor_set, _ = compile_protos([tmp_path / "a.proto"], [tmp_path])
    schema = load_schema(descriptor_set)
    assert {name: f.generate for name, f in schema.files.items()} == {"b.proto": False, "a.proto": True}
    schema = load_schema(descriptor_set, generate_imports=True)
    assert all(f.generate for f in schema.files.values())


# -- cardinality --------------------------------------------------------------


def test_proto3_presence(schema):
    f = fields(schema, "demo.Optionals")
    assert f["o_int32"].cardinality is Cardinality.OPTIONAL  # proto3 optional
    assert f["o_point"].cardinality is Cardinality.OPTIONAL  # messages always track presence
    assert fields(schema, "demo.Scalars")["f_int32"].cardinality is Cardinality.SINGULAR
    assert schema.messages["demo.Optionals"].oneofs == []  # synthetic oneofs are hidden


def test_repeated_fields_carry_element_type_and_count(schema):
    f = fields(schema, "demo.Repeats")
    assert f["r_string"].cardinality is Cardinality.REPEATED
    assert f["r_string"].type == TypeRef(Kind.STRING, max_length=6)
    assert f["r_string"].max_count == 3
    assert f["r_point"].type == TypeRef(Kind.MESSAGE, "common.Point")


def test_map_fields_carry_key_and_value_types(schema):
    f = fields(schema, "demo.Maps")
    assert f["by_name"].cardinality is Cardinality.MAP
    assert f["by_name"].key_type == TypeRef(Kind.STRING, max_length=5)
    assert f["by_name"].type == TypeRef(Kind.INT32)
    assert f["points"].key_type == TypeRef(Kind.INT64)
    assert f["points"].type == TypeRef(Kind.MESSAGE, "common.Point")
    assert f["flags"].type == TypeRef(Kind.BYTES, max_size=3)
    assert f["labels"].key_type == TypeRef(Kind.STRING, max_length=3)  # max_key_length
    assert f["labels"].type == TypeRef(Kind.STRING, max_length=8)
    assert "demo.Maps.ByNameEntry" not in schema.messages  # map entries are not messages


def test_oneof_members(schema):
    message = schema.messages["demo.Choice"]
    (oneof,) = message.oneofs
    assert oneof.name == "value"
    assert [f.name for f in oneof.fields] == ["number", "text", "point", "blob", "color", "ratio", "flag"]
    assert all(f.cardinality is Cardinality.ONEOF and f.oneof == "value" for f in oneof.fields)
    assert fields(schema, "demo.Choice")["after"].cardinality is Cardinality.SINGULAR


def test_proto2_required_optional_and_defaults(schema):
    header = fields(schema, "legacy.v1.Header")
    assert header["version"].cardinality is Cardinality.REQUIRED
    assert header["level"].cardinality is Cardinality.OPTIONAL
    assert header["level"].default == 1  # first value of a closed enum
    f = fields(schema, "legacy.v1.Record")
    assert f["header"].cardinality is Cardinality.REQUIRED
    assert f["count"].default == -7
    assert f["unit"].default == "m/s"
    assert f["magic"].default == b"\x01\xff"
    assert f["scale"].default == 1.5
    assert f["gain"].default == math.inf
    assert math.isnan(f["offset"].default)
    assert f["enabled"].default is True
    assert f["level"].default == 2
    assert f["big"].default == 2**64 - 1
    assert f["small"].default == -(2**63)
    assert f["plain"].default is None
    assert f["samples"].cardinality is Cardinality.REPEATED


def test_proto2_group_is_a_nested_message(schema):
    f = fields(schema, "legacy.v1.Record")
    assert f["extra"].type == TypeRef(Kind.MESSAGE, "legacy.v1.Record.Extra")
    assert [x.name for x in schema.messages["legacy.v1.Record.Extra"].fields] == ["code"]


def test_reserved_fields_are_ignored(schema):
    numbers = {f.number for f in schema.messages["legacy.v1.Record"].fields}
    assert numbers.isdisjoint({4, 15, 16, 17, 18, 19})


def test_extensions_are_skipped_with_a_warning(load, capsys):
    schema = load(
        {"x.proto": 'syntax = "proto2"; message M { extensions 10 to 20; } extend M { optional int32 e = 10; }'}
    )
    assert schema.messages["M"].fields == []
    assert "M: extensions are not part of the generated struct" in capsys.readouterr().err


def test_editions_features_decide_presence(schema):
    f = fields(schema, "ed.Edition")
    assert f["explicit"].cardinality is Cardinality.OPTIONAL
    assert f["implicit"].cardinality is Cardinality.SINGULAR
    assert f["required"].cardinality is Cardinality.REQUIRED
    assert f["with_default"].default == 42
    assert f["closed"].default == 1
    assert f["delimited"].type == TypeRef(Kind.MESSAGE, "ed.Sub")


# -- capacity options ---------------------------------------------------------


def test_nanopb_options_are_accepted(schema):
    f = fields(schema, "nano.Sample")
    assert f["label"].type.max_length == 11  # nanopb max_size includes the NUL
    assert f["title"].type.max_length == 5
    assert f["payload"].type.max_size == 6
    assert f["values"].max_count == 5
    assert f["plain"].type == TypeRef(Kind.INT32)


def test_ailuropoda_option_takes_precedence_over_nanopb(load):
    source = (
        'syntax = "proto3"; import "ailuropoda.proto"; import "nanopb.proto"; message B { '
        "string s = 1 [(nanopb).max_length = 9, (ailuropoda.field).max_length = 4]; "
        "repeated bytes r = 2 [(nanopb).max_count = 7, (nanopb).max_size = 6, (ailuropoda.field).max_size = 3]; }"
    )
    schema = load({"b.proto": source, "nanopb.proto": (PROTOS / "nanopb.proto").read_text()}, "b.proto")
    f = fields(schema, "B")
    assert f["s"].type.max_length == 4
    assert (f["r"].max_count, f["r"].type.max_size) == (7, 3)


def test_defaults_of_oneof_members_are_ignored(load):
    schema = load({"o.proto": 'syntax = "proto2"; message O { oneof k { int32 a = 1 [default = 5]; int32 b = 2; } }'})
    assert fields(schema, "O")["a"].default is None
    assert fields(schema, "O")["a"].cardinality is Cardinality.ONEOF


def test_cli_defaults_bound_fields_without_options(load):
    schema = load(
        {
            "d.proto": 'syntax = "proto3"; message D { string s = 1; bytes b = 2; repeated int32 r = 3; map<string, bytes> m = 4; }'
        },
        defaults=Defaults(max_length=10, max_size=20, max_count=30),
    )
    f = fields(schema, "D")
    assert f["s"].type.max_length == 10
    assert f["b"].type.max_size == 20
    assert f["r"].max_count == 30
    assert (f["m"].key_type.max_length, f["m"].type.max_size, f["m"].max_count) == (10, 20, 30)


def test_field_option_overrides_default(load):
    schema = load(
        {"d.proto": HEADER + "message D { string s = 1 [(ailuropoda.field).max_length = 3]; }"},
        defaults=Defaults(max_length=10),
    )
    assert fields(schema, "D")["s"].type.max_length == 3


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            "string s = 1;",
            "D.s: string has no bound: set [(ailuropoda.field).max_length = N] or pass --default-max-length",
        ),
        ("bytes b = 1;", "D.b: bytes has no bound: set [(ailuropoda.field).max_size = N] or pass --default-max-size"),
        ("repeated int32 r = 1;", "D.r: repeated field has no bound: set [(ailuropoda.field).max_count = N]"),
        ("map<int32, int32> m = 1;", "D.m: map has no bound: set [(ailuropoda.field).max_count = N]"),
        ("repeated string r = 1 [(ailuropoda.field).max_count = 2];", "D.r: string has no bound"),
        ("map<string, int32> m = 1 [(ailuropoda.field).max_count = 2];", "D.m: string has no bound"),
    ],
)
def test_unbounded_field_is_rejected(load, body, message):
    with pytest.raises(SchemaError) as error:
        load({"d.proto": HEADER + f"message D {{ {body} }}"})
    assert message in str(error.value)


def test_all_unbounded_fields_are_reported_together(load):
    with pytest.raises(SchemaError) as error:
        load({"d.proto": HEADER + "message D { string s = 1; } message E { bytes b = 1; }"})
    assert "D.s: string has no bound" in str(error.value)
    assert "E.b: bytes has no bound" in str(error.value)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("int32 x = 1 [(ailuropoda.field).max_length = 4];", "D.x: option max_length does not apply to this field"),
        ("string s = 1 [(ailuropoda.field) = { max_length: 4 max_count: 2 }];", "D.s: option max_count does not apply"),
        ("string s = 1 [(ailuropoda.field) = { max_length: 4 max_size: 2 }];", "D.s: option max_size does not apply"),
        (
            "map<int32, string> m = 1 [(ailuropoda.field) = { max_length: 4 max_count: 2 max_key_length: 2 }];",
            "D.m: option max_key_length does not apply",
        ),
        ("string s = 1 [(ailuropoda.field).max_length = 0];", "D.s: max_length must be at least 1"),
        ("bytes b = 1 [(ailuropoda.field).max_size = 0];", "D.b: max_size must be at least 1"),
        ("repeated int32 r = 1 [(ailuropoda.field).max_count = 0];", "D.r: max_count must be at least 1"),
    ],
)
def test_misused_option_is_rejected(load, body, message):
    with pytest.raises(SchemaError) as error:
        load({"d.proto": HEADER + f"message D {{ {body} }}"})
    assert message in str(error.value)


@pytest.mark.parametrize(
    ("field", "message"),
    [
        (
            'optional string s = 1 [default = "toolong", (ailuropoda.field).max_length = 3];',
            "longer than max_length = 3",
        ),
        ('optional bytes b = 1 [default = "toolong", (ailuropoda.field).max_size = 3];', "longer than max_size = 3"),
        ('optional string s = 1 [default = "a\\000b", (ailuropoda.field).max_length = 8];', "contains a NUL character"),
    ],
)
def test_default_that_does_not_fit_is_rejected(load, field, message):
    source = f'syntax = "proto2"; import "ailuropoda.proto"; message D {{ {field} }}'
    with pytest.raises(SchemaError) as error:
        load({"d.proto": source})
    assert message in str(error.value)


# -- unsupported schemas ------------------------------------------------------


def test_directly_recursive_message_is_rejected(load):
    with pytest.raises(SchemaError) as error:
        load({"r.proto": 'syntax = "proto3"; package p; message Node { Node next = 1; }'})
    assert "recursive message type: p.Node -> p.Node" in str(error.value)
    assert "no fixed-size C representation" in str(error.value)


def test_mutually_recursive_messages_are_rejected(load):
    source = HEADER + (
        "message A { B b = 1; } "
        "message B { repeated C c = 1 [(ailuropoda.field).max_count = 2]; } "
        "message C { map<int32, A> a = 1 [(ailuropoda.field).max_count = 2]; }"
    )
    with pytest.raises(SchemaError) as error:
        load({"r.proto": source})
    assert "recursive message type: A -> B -> C -> A" in str(error.value)


def test_recursion_through_oneof_is_rejected(load):
    with pytest.raises(SchemaError, match="recursive message type: T -> T"):
        load({"r.proto": 'syntax = "proto3"; message T { oneof k { T left = 1; int32 leaf = 2; } }'})


@pytest.mark.parametrize(
    ("wkt_file", "wkt_type", "reason"),
    [
        ("any", "Any", "google.protobuf.Any is not supported: it carries an arbitrary protobuf-encoded message"),
        ("struct", "Struct", "google.protobuf.Struct is not supported: it is a dynamically typed, recursive value"),
        ("struct", "Value", "google.protobuf.Value is not supported"),
        ("struct", "ListValue", "google.protobuf.ListValue is not supported"),
    ],
)
def test_unsupported_well_known_type_is_rejected(load, wkt_file, wkt_type, reason):
    source = f'syntax = "proto3"; import "google/protobuf/{wkt_file}.proto"; message W {{ google.protobuf.{wkt_type} v = 1; }}'
    with pytest.raises(SchemaError) as error:
        load({"w.proto": source}, "w.proto")
    assert f"W.v: {reason}" in str(error.value)


def test_unused_import_of_unsupported_file_is_harmless(load):
    schema = load(
        {"w.proto": 'syntax = "proto3"; import "google/protobuf/struct.proto"; message W { int32 v = 1; }'}, "w.proto"
    )
    assert list(schema.files) == ["w.proto"]


def test_generating_an_unsupported_file_is_rejected(tmp_path):
    (tmp_path / "w.proto").write_text('syntax = "proto3"; import "google/protobuf/any.proto"; message W {}')
    descriptor_set, _ = compile_protos([tmp_path / "w.proto"], [tmp_path])
    with pytest.raises(SchemaError, match="google/protobuf/any.proto cannot be generated"):
        load_schema(descriptor_set, ["google/protobuf/any.proto"])


def test_well_known_timestamp_is_a_plain_message(schema):
    timestamp = schema.messages["google.protobuf.Timestamp"]
    assert [(f.name, f.number, f.type.kind) for f in timestamp.fields] == [
        ("seconds", 1, Kind.INT64),
        ("nanos", 2, Kind.INT32),
    ]
    assert fields(schema, "demo.Outer")["created"].type.type_name == "google.protobuf.Timestamp"


def test_remaining_well_known_types_are_plain_messages_given_defaults(load):
    names = ["timestamp", "duration", "wrappers", "field_mask", "empty"]
    imports = "".join(f'import "google/protobuf/{n}.proto"; ' for n in names)
    body = "google.protobuf.FieldMask mask = 1; google.protobuf.Empty none = 2; google.protobuf.StringValue s = 3;"
    schema = load(
        {"w.proto": f'syntax = "proto3"; {imports} message W {{ {body} }}'},
        "w.proto",
        defaults=Defaults(max_length=20, max_size=20, max_count=5),
    )
    paths = schema.messages["google.protobuf.FieldMask"].fields[0]
    assert (paths.cardinality, paths.type.max_length, paths.max_count) == (Cardinality.REPEATED, 20, 5)
    assert schema.messages["google.protobuf.Empty"].fields == []
    assert not schema.files["google/protobuf/wrappers.proto"].omitted
    assert len(schema.files["google/protobuf/wrappers.proto"].messages) == 9


def test_unbounded_message_in_an_import_is_omitted_when_unused(schema):
    wrappers = schema.files["google/protobuf/wrappers.proto"]
    assert "google.protobuf.Int32Value" in schema.messages
    assert "google.protobuf.StringValue" not in schema.messages
    omitted = dict(wrappers.omitted)
    assert "string has no bound" in omitted["google.protobuf.StringValue"]
    assert "bytes has no bound" in omitted["google.protobuf.BytesValue"]


def test_unbounded_message_in_an_import_is_an_error_when_used(load):
    source = (
        'syntax = "proto3"; import "google/protobuf/wrappers.proto"; message W { google.protobuf.StringValue s = 1; }'
    )
    with pytest.raises(SchemaError) as error:
        load({"w.proto": source}, "w.proto")
    assert "google.protobuf.StringValue.value: string has no bound" in str(error.value)
    schema = load({"w.proto": source}, "w.proto", defaults=Defaults(max_length=12, max_size=12))
    assert schema.messages["google.protobuf.StringValue"].fields[0].type.max_length == 12


def test_omission_cascades_to_unused_dependents(load):
    sources = {
        "lib.proto": 'syntax = "proto3"; message Bad { string s = 1; } message UsesBad { Bad b = 1; } message Good { int32 x = 1; }',
        "app.proto": 'syntax = "proto3"; import "lib.proto"; message App { Good g = 1; }',
    }
    schema = load(sources, "app.proto")
    assert [m.full_name for m in schema.files["lib.proto"].messages] == ["Good"]
    assert dict(schema.files["lib.proto"].omitted)["UsesBad"] == "depends on Bad"


def test_type_from_an_options_file_is_rejected(load):
    sources = {
        "opts.proto": 'syntax = "proto2"; import "google/protobuf/descriptor.proto"; message Data { optional int32 x = 1; } '
        "extend google.protobuf.FieldOptions { optional int32 my_opt = 50001; }",
        "app.proto": 'syntax = "proto3"; import "opts.proto"; message App { Data d = 1; }',
    }
    with pytest.raises(SchemaError, match="App.d: message type Data is declared in opts.proto, which is not generated"):
        load(sources, "app.proto")


def test_enum_from_an_options_file_is_rejected(load):
    sources = {
        "opts.proto": 'syntax = "proto2"; import "google/protobuf/descriptor.proto"; enum E { E_A = 0; } '
        "extend google.protobuf.FieldOptions { optional int32 my_opt = 50001; }",
        "app.proto": 'syntax = "proto2"; import "opts.proto"; message App { optional E e = 1; }',
    }
    with pytest.raises(SchemaError, match="App.e: enum type E is declared in opts.proto, which is not generated"):
        load(sources, "app.proto")


def test_options_file_is_generated_when_requested(load):
    source = (
        'syntax = "proto2"; import "google/protobuf/descriptor.proto"; message Data { optional int32 x = 1; } '
        "extend google.protobuf.FieldOptions { optional int32 my_opt = 50001; }"
    )
    assert "Data" in load({"opts.proto": source}).messages


def test_colliding_c_identifiers_are_rejected(load):
    source = 'syntax = "proto3"; package p; message A_B { int32 x = 1; } message A { message B { int32 y = 1; } }'
    with pytest.raises(SchemaError, match="C identifier p_A_B is produced by both p.A_B and p.A.B"):
        load({"c.proto": source})


# -- descriptor sets and protoc -----------------------------------------------


def test_requested_file_must_be_in_the_descriptor_set(tmp_path):
    (tmp_path / "a.proto").write_text('syntax = "proto3"; message A {}')
    descriptor_set, _ = compile_protos([tmp_path / "a.proto"], [tmp_path])
    with pytest.raises(SchemaError, match="missing.proto is not in the descriptor set"):
        load_schema(descriptor_set, ["missing.proto"])


def test_inconsistent_descriptor_set_is_rejected(tmp_path):
    (tmp_path / "a.proto").write_text('syntax = "proto3"; import "b.proto"; message A { B b = 1; }')
    (tmp_path / "b.proto").write_text('syntax = "proto3"; message B {}')
    from google.protobuf import descriptor_pb2

    full, _ = compile_protos([tmp_path / "a.proto"], [tmp_path])
    file_set = descriptor_pb2.FileDescriptorSet.FromString(full)
    del file_set.file[0]  # drop b.proto: a.proto now has an unresolved import
    with pytest.raises(SchemaError, match="invalid descriptor set"):
        load_schema(file_set.SerializeToString())


def test_protoc_errors_are_reported(tmp_path):
    (tmp_path / "bad.proto").write_text('syntax = "proto3"; message {')
    with pytest.raises(SchemaError, match="protoc failed:\n.*bad.proto"):
        compile_protos([tmp_path / "bad.proto"], [])


def test_missing_proto_file_is_reported(tmp_path):
    with pytest.raises(SchemaError, match="proto file not found: .*nope.proto"):
        compile_protos([tmp_path / "nope.proto"], [])


def test_compile_protos_rejects_missing_and_flag_like_arguments(tmp_path):
    proto = tmp_path / "a.proto"
    proto.write_text('syntax = "proto3"; message A {}')

    with pytest.raises(SchemaError, match="include directory not found"):
        compile_protos([proto], [tmp_path / "missing_dir"])

    for bad_dir in ("-flag", "--plugin=evil", "@respfile"):
        with pytest.raises(SchemaError, match="include directory must not start with '-' or '@'"):
            compile_protos([proto], [Path(bad_dir)])

    for bad_name in ("-evil.proto", "@args.proto"):
        bad_proto = tmp_path / bad_name
        bad_proto.write_text('syntax = "proto3"; message Bad {}')
        with pytest.raises(SchemaError, match="proto file name must not start with '-' or '@'"):
            compile_protos([bad_proto], [tmp_path])


def test_input_directory_is_an_implicit_include_dir(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.proto").write_text('syntax = "proto3"; message A {}')
    _, names = compile_protos([tmp_path / "sub" / "a.proto"], [])
    assert names == ["a.proto"]
    _, names = compile_protos([tmp_path / "sub" / "a.proto"], [tmp_path])
    assert names == ["sub/a.proto"]
    # the first include directory that contains the file names it
    (tmp_path / "other").mkdir()
    _, names = compile_protos([tmp_path / "sub" / "a.proto"], [tmp_path / "other", tmp_path / "sub", tmp_path])
    assert names == ["a.proto"]


def test_find_protoc_prefers_explicit_then_environment(monkeypatch):
    python = sys.executable
    assert find_protoc(python) == [python]
    monkeypatch.setenv("AILUROPODA_PROTOC", python)
    assert find_protoc() == [python]
    with pytest.raises(SchemaError, match="protoc not found: /no/such/protoc"):
        find_protoc("/no/such/protoc")


def test_find_protoc_uses_path_then_bundled_compiler(monkeypatch):
    monkeypatch.delenv("AILUROPODA_PROTOC", raising=False)
    monkeypatch.setattr(frontend.shutil, "which", lambda name: "/usr/bin/protoc")
    assert find_protoc() == ["/usr/bin/protoc"]
    monkeypatch.setattr(frontend.shutil, "which", lambda name: None)
    assert find_protoc() == [sys.executable, "-m", "grpc_tools.protoc"]
    monkeypatch.setattr(frontend.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(SchemaError, match="no protobuf compiler found"):
        find_protoc()


def test_bundled_grpcio_tools_compiler_produces_the_same_schema(monkeypatch, schema):
    """Without protoc on PATH the compiler inside grpcio-tools is run for real."""
    real_which = frontend.shutil.which
    monkeypatch.delenv("AILUROPODA_PROTOC", raising=False)
    monkeypatch.setattr(frontend.shutil, "which", lambda name: None if name == "protoc" else real_which(name))
    bundled = load_proto_files([PROTOS / "kitchen.proto"], [PROTOS])
    assert bundled.messages["demo.Maps"] == schema.messages["demo.Maps"]
    assert bundled.messages["google.protobuf.Timestamp"] == schema.messages["google.protobuf.Timestamp"]
