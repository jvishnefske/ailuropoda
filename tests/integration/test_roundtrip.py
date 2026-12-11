"""Generated C against cbor2: both directions, for every mapping rule.

Each check sends cbor2-encoded bytes to the C decoder, has the C encoder
write the struct back, and compares the result with the reference model
(byte for byte) and with what cbor2 decodes from it.
"""

from __future__ import annotations

import cbor2
import pytest

from model import Model, same, shortest_float
from samples import SAMPLES

CASES = [(name, index) for name, values in SAMPLES.items() for index in range(len(values))]


def roundtrip(build, name: str, value: dict) -> bytes:
    model = Model(build.schema, build.keys)
    wire = cbor2.dumps(model.to_object(name, value))  # plain cbor2 output: 64-bit floats, zeros included
    result = build.transcode(name, wire)
    assert result.ok, (result, wire.hex())
    assert result.consumed == len(wire)
    assert result.output == model.canonical(name, value), result.output.hex()
    assert same(cbor2.loads(result.output), model.expected_object(name, value))
    # the canonical form is a fixed point
    again = build.transcode(name, result.output)
    assert again.ok and again.output == result.output
    return result.output


@pytest.mark.parametrize("keys", ["number", "name", "json"])
@pytest.mark.parametrize(("name", "index"), CASES, ids=[f"{n}[{i}]" for n, i in CASES])
def test_sample_round_trips_through_c(build, keys, name, index):
    roundtrip(build(keys), name, SAMPLES[name][index])


def test_samples_cover_every_field_of_every_message(number_build):
    messages = number_build.schema.messages
    for name, values in SAMPLES.items():
        assert {key for value in values for key in value} == {f.name for f in messages[name].fields}, name
    embedded = {dependency for message in messages.values() for dependency in message.message_dependencies()}
    own = {name for name in messages if not name.startswith("google.protobuf.")}
    assert own <= set(SAMPLES) | embedded


# -- golden bytes ---------------------------------------------------------------

GOLDEN = [
    ("common.Point", {}, "a0"),
    ("common.Point", {"x": 1, "y": -2}, "a2 01 01 02 21"),
    ("demo.Scalars", {"f_bool": True, "f_string": "hi", "f_far": 5}, "a3 0d f5 0e 62 6869 19 03e8 05"),
    ("demo.Scalars", {"f_float": 1.5, "f_double": 0.1}, "a2 0b f9 3e00 0c fb 3fb999999999999a"),
    ("demo.Scalars", {"f_float": 65504.0, "f_double": 100000.0}, "a2 0b f9 7bff 0c fa 47c35000"),
    ("demo.Scalars", {"f_uint64": 2**64 - 1, "f_sint64": -(2**63)}, "a2 04 1b ffffffffffffffff 06 3b 7fffffffffffffff"),
    ("demo.Scalars", {"f_bytes": b"\x01\x02", "f_enum": -3}, "a2 0f 42 0102 10 22"),
    ("google.protobuf.Timestamp", {"seconds": 1700000000, "nanos": 5}, "a2 01 1a 6553f100 02 05"),
    ("demo.Repeats", {"r_int32": [1, -1], "r_string": ["a", ""]}, "a2 01 82 01 20 02 82 61 61 60"),
    # map keys in bytewise order of their encoding: 1, 24, then the negative -1
    ("demo.Maps", {"by_id": {-1: "b", 24: "c", 1: "a"}}, "a1 02 a3 01 6161 1818 6163 20 6162"),
    # text keys: shorter first
    ("demo.Maps", {"by_name": {"zz": 1, "b": 2, "a": 3}}, "a1 01 a3 6161 03 6162 02 627a7a 01"),
    ("demo.Maps", {"flags": {True: b"\x01", False: b""}}, "a1 04 a2 f4 40 f5 41 01"),
    ("demo.Choice", {"point": {"x": 1}, "after": 2}, "a2 03 a1 01 01 07 02"),
    ("demo.Optionals", {"o_int32": 0, "o_point": {}}, "a2 01 00 09 a0"),
    ("legacy.v1.Header", {"version": 0, "name": ""}, "a2 01 00 02 60"),
]


@pytest.mark.parametrize(("name", "value", "golden"), GOLDEN)
def test_golden_bytes_with_field_number_keys(number_build, name, value, golden):
    expected = bytes.fromhex(golden)
    assert roundtrip(number_build, name, value) == expected
    # and the golden bytes themselves decode in C to the same thing
    assert number_build.transcode(name, expected).output == expected


def test_golden_bytes_with_name_and_json_keys(build):
    value = {"f_bool": True, "f_far": 5}
    by_name = "a2 65 665f666172 05 66 665f626f6f6c f5"  # "f_far" (5 bytes) sorts before "f_bool" (6)
    by_json = "a2 64 66466172 05 65 66426f6f6c f5"  # "fFar", "fBool"
    assert roundtrip(build("name"), "demo.Scalars", value) == bytes.fromhex(by_name)
    assert roundtrip(build("json"), "demo.Scalars", value) == bytes.fromhex(by_json)


# The shortest floating point form that keeps the value, at the edges of the
# half and single precision ranges. Expected bytes are written out by hand.
FLOATS = [
    (1.0, "f9 3c00"),
    (2048.0, "f9 6800"),
    (2049.0, "fa 45001000"),  # one mantissa bit more than half precision has
    (1.00048828125, "fa 3f801000"),  # 1 + 2^-11
    (1.0009765625, "f9 3c01"),  # 1 + 2^-10: the smallest half-precision step
    (65504.0, "f9 7bff"),  # largest finite half
    (65520.0, "fa 477ff000"),
    (65536.0, "fa 47800000"),
    (2.0**-14, "f9 0400"),  # smallest normal half
    (2.0**-14 * (1 + 2.0**-10), "f9 0401"),
    (2.0**-15, "f9 0200"),  # subnormal half
    (3 * 2.0**-24, "f9 0003"),
    (2.0**-24, "f9 0001"),  # smallest subnormal half
    (-(2.0**-24), "f9 8001"),
    (1.5 * 2.0**-24, "fa 33c00000"),  # between two subnormal halves
    (2.0**-25, "fa 33000000"),
    (2.0**-149, "fa 00000001"),  # smallest subnormal single
    (3.4028234663852886e38, "fa 7f7fffff"),  # largest finite single
    (float("inf"), "f9 7c00"),
    (float("-inf"), "f9 fc00"),
    (float("nan"), "f9 7e00"),
    (-0.0, "f9 8000"),
]
DOUBLES_ONLY = [
    (1.0 + 2.0**-24, "fb 3ff0000010000000"),  # one bit more than single precision has
    (2.0**-150, "fb 3690000000000000"),  # below the smallest subnormal single
    (1e39, "fb 48078287f49c4a1d"),  # above the single range
    (0.1, "fb 3fb999999999999a"),
]


@pytest.mark.parametrize(("value", "encoded"), FLOATS)
def test_shortest_float_form_for_float_and_double_fields(number_build, value, encoded):
    expected = bytes.fromhex(encoded)
    assert shortest_float(value) == expected  # the reference model agrees with the hand-written bytes
    for key in (11, 12):  # f_float, f_double
        wire = cbor2.dumps({key: value})  # cbor2 writes 64-bit floats
        assert number_build.transcode("demo.Scalars", wire).output == bytes([0xA1, key]) + expected


@pytest.mark.parametrize(("value", "encoded"), DOUBLES_ONLY)
def test_double_field_keeps_values_that_need_64_bits(number_build, value, encoded):
    expected = bytes.fromhex(encoded)
    assert shortest_float(value) == expected
    assert number_build.transcode("demo.Scalars", cbor2.dumps({12: value})).output == b"\xa1\x0c" + expected


# -- lenient decoding -------------------------------------------------------------


def test_unknown_keys_of_any_type_are_skipped(number_build):
    known = {1: 5, 2: -6}
    unknown = {
        99: {"nested": [1, 2, {"deep": b"bytes"}]},
        -1: "negative key",
        "text": 1.5,
        2**40: [[], {}],
        100: cbor2.CBORTag(1, 1700000000),
        101: cbor2.CBORTag(55799, cbor2.CBORTag(2, [cbor2.CBORTag(3, b"")])),
        cbor2.CBORTag(4, "tagged key"): 0,
        (1, 2): None,
    }
    wire = cbor2.dumps({99: unknown[99], 1: 5, **unknown, 2: -6})
    result = number_build.transcode("common.Point", wire)
    assert result.ok and result.consumed == len(wire)
    assert cbor2.loads(result.output) == known


def test_unknown_text_keys_are_skipped_with_name_keys(build):
    named = build("name")
    wire = cbor2.dumps(
        {"x": 5, "z": [1, 2], "a much longer key than any field name": {"k": 1}, 7: 7, "": 0, "y": -6, "xy": 1}
    )
    result = named.transcode("common.Point", wire)
    assert result.ok and result.consumed == len(wire)
    assert cbor2.loads(result.output) == {"x": 5, "y": -6}


def test_indefinite_length_containers_and_strings_are_accepted(number_build):
    # {_ 1: [_ 1, -1], 2: [_ (_ "a", "b"), ""], 3: [(_ h'01', h'0203')]}
    wire = bytes.fromhex("bf 01 9f 01 20 ff 02 9f 7f 6161 6162 ff 60 ff 03 81 5f 41 01 42 0203 ff ff")
    result = number_build.transcode("demo.Repeats", wire)
    assert result.ok and result.consumed == len(wire)
    assert cbor2.loads(result.output) == {1: [1, -1], 2: ["ab", ""], 3: [b"\x01\x02\x03"]}


def test_half_and_single_precision_input_is_accepted_for_both_widths(number_build):
    wire = bytes.fromhex("a2 0b fa 3fc00000 0c f9 3e00")  # float field as single, double field as half
    assert number_build.transcode("demo.Scalars", wire).output == bytes.fromhex("a2 0b f9 3e00 0c f9 3e00")
    subnormal = bytes.fromhex("a1 0c f9 0001")  # smallest half subnormal
    assert cbor2.loads(number_build.transcode("demo.Scalars", subnormal).output) == {12: 5.960464477539063e-08}


def test_double_input_for_a_float_field_is_rounded(number_build):
    result = number_build.transcode("demo.Scalars", cbor2.dumps({11: 0.1}))
    assert result.output == bytes.fromhex("a1 0b fa 3dcccccd")


def test_non_shortest_integer_encodings_are_normalised(number_build):
    wire = bytes.fromhex("a2 1801 1b 0000000000000005 02 39 0000")  # key 1 in two bytes, 5 in nine, -1 in three
    assert number_build.transcode("common.Point", wire).output == bytes.fromhex("a2 01 05 02 20")


def test_trailing_bytes_are_left_for_the_caller(number_build):
    result = number_build.transcode("common.Point", bytes.fromhex("a1 01 05 ff ff"))
    assert result.ok and result.consumed == 3


# -- rejected input -----------------------------------------------------------------


def expect_error(build, name: str, wire: bytes, error: str) -> None:
    result = build.transcode(name, wire)
    assert result.decode_error == build.errors[error], (result, wire.hex())


@pytest.mark.parametrize(
    ("name", "obj", "error"),
    [
        # wrong CBOR type
        ("common.Point", {1: "one"}, "CborErrorIllegalType"),
        ("common.Point", {1: 1.0}, "CborErrorIllegalType"),
        ("common.Point", [1, 2], "CborErrorIllegalType"),
        ("common.Point", 5, "CborErrorIllegalType"),
        ("demo.Scalars", {11: 1}, "CborErrorIllegalType"),
        ("demo.Scalars", {13: 1}, "CborErrorIllegalType"),
        ("demo.Scalars", {14: b"bytes"}, "CborErrorIllegalType"),
        ("demo.Scalars", {15: "text"}, "CborErrorIllegalType"),
        ("demo.Scalars", {1: None}, "CborErrorIllegalType"),
        ("demo.Scalars", {1: cbor2.CBORTag(2, 5)}, "CborErrorIllegalType"),
        ("demo.Optionals", {9: [1]}, "CborErrorIllegalType"),
        ("demo.Repeats", {1: 5}, "CborErrorIllegalType"),
        ("demo.Repeats", {1: {1: 1}}, "CborErrorIllegalType"),
        ("demo.Maps", {1: [1]}, "CborErrorIllegalType"),
        ("demo.Maps", {1: {5: 1}}, "CborErrorIllegalType"),
        # out of range for the C type
        ("demo.Scalars", {1: 2**31}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {1: -(2**31) - 1}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {2: 2**63}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {2: -(2**63) - 1}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {3: 2**32}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {3: -1}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {4: -1}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {11: 1e39}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {11: -1e39}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {16: 2**31}, "CborErrorDataTooLarge"),
        # over capacity
        ("demo.Scalars", {14: "x" * 17}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {14: "x" * 5000}, "CborErrorDataTooLarge"),
        ("demo.Scalars", {15: bytes(9)}, "CborErrorDataTooLarge"),
        ("demo.Repeats", {1: [1, 2, 3, 4, 5]}, "CborErrorTooManyItems"),
        ("demo.Repeats", {2: ["sevenb7"]}, "CborErrorDataTooLarge"),
        ("demo.Repeats", {3: [bytes(4)]}, "CborErrorDataTooLarge"),
        ("demo.Repeats", {4: [{}, {}, {}, {}]}, "CborErrorTooManyItems"),
        ("demo.Maps", {1: {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5}}, "CborErrorTooManyItems"),
        ("demo.Maps", {1: {"sixsix": 1}}, "CborErrorDataTooLarge"),
        ("demo.Maps", {7: {"abcd": ""}}, "CborErrorDataTooLarge"),
        ("demo.Choice", {2: "nine char"}, "CborErrorDataTooLarge"),
        # values the schema does not allow
        ("demo.Scalars", {16: 3}, "CborErrorImproperValue"),
        ("demo.Repeats", {5: [0, 99]}, "CborErrorImproperValue"),
        ("demo.Maps", {6: {1: 5}}, "CborErrorImproperValue"),
        ("legacy.v1.Header", {1: 1, 2: "n", 3: 0}, "CborErrorImproperValue"),
        ("demo.Scalars", {14: "a\0b"}, "CborErrorImproperValue"),
        # missing required fields
        ("legacy.v1.Header", {}, "CborErrorTooFewItems"),
        ("legacy.v1.Header", {1: 1}, "CborErrorTooFewItems"),
        ("legacy.v1.Record", {2: 5}, "CborErrorTooFewItems"),
        ("legacy.v1.Record", {1: {1: 1}}, "CborErrorTooFewItems"),
        ("ed.Edition", {1: 1}, "CborErrorTooFewItems"),
    ],
)
def test_invalid_input_is_rejected(number_build, name, obj, error):
    expect_error(number_build, name, cbor2.dumps(obj), error)


@pytest.mark.parametrize(
    ("name", "wire", "error"),
    [
        ("common.Point", "a2 01 01 01 02", "CborErrorDuplicateObjectKeys"),
        ("common.Point", "a2 01 01 1801 02", "CborErrorDuplicateObjectKeys"),  # same key, different encoding
        ("demo.Maps", "a1 02 a2 01 6161 01 6162", "CborErrorDuplicateObjectKeys"),
        ("demo.Maps", "a1 01 a2 6161 01 6161 02", "CborErrorDuplicateObjectKeys"),
        ("demo.Choice", "a2 01 05 02 6161", "CborErrorDuplicateObjectKeys"),  # two members of one oneof
        ("demo.Scalars", "a1 0e 62 c328", "CborErrorInvalidUtf8TextString"),
        ("demo.Scalars", "a1 0e 63 eda080", "CborErrorInvalidUtf8TextString"),  # surrogate
        ("demo.Scalars", "a1 0e 62 c0af", "CborErrorInvalidUtf8TextString"),  # overlong
        ("demo.Scalars", "a1 0e 64 f4908080", "CborErrorInvalidUtf8TextString"),  # above U+10FFFF
        ("demo.Scalars", "a1 0e 61 80", "CborErrorInvalidUtf8TextString"),
        ("demo.Scalars", "a1 0e 62 e282", "CborErrorInvalidUtf8TextString"),  # truncated sequence
        ("demo.Scalars", "a1 0e 63 e28228", "CborErrorInvalidUtf8TextString"),
        ("demo.Scalars", "a1 0e 64 f0808080", "CborErrorInvalidUtf8TextString"),
        ("common.Point", "", "CborErrorUnexpectedEOF"),
        ("common.Point", "bf 01", "CborErrorUnexpectedEOF"),
        ("demo.Scalars", "a1 0e 7b ffffffffffffffff 61", "CborErrorUnexpectedEOF"),  # huge declared length
    ],
)
def test_malformed_bytes_are_rejected(number_build, name, wire, error):
    expect_error(number_build, name, bytes.fromhex(wire), error)


def test_strings_at_exact_capacity_are_accepted(number_build):
    for obj in ({14: "x" * 16}, {14: "\u00e9" * 8}, {15: bytes(8)}):
        assert number_build.transcode("demo.Scalars", cbor2.dumps(obj)).ok


def test_name_key_decoder_rejects_what_the_number_key_decoder_rejects(build):
    named = build("name")
    expect_error(named, "common.Point", cbor2.dumps({"x": "one"}), "CborErrorIllegalType")
    expect_error(named, "common.Point", bytes.fromhex("a2 6178 01 6178 02"), "CborErrorDuplicateObjectKeys")
    expect_error(named, "legacy.v1.Header", cbor2.dumps({"version": 1}), "CborErrorTooFewItems")
    expect_error(named, "demo.Scalars", cbor2.dumps({"f_string": "x" * 17}), "CborErrorDataTooLarge")


@pytest.mark.parametrize("keys", ["number", "name"])
def test_every_truncation_of_a_valid_message_is_rejected(build, keys):
    built = build(keys)
    model = Model(built.schema, keys)
    for name, values in SAMPLES.items():
        wire = model.canonical(name, max(values, key=lambda v: len(model.canonical(name, v))))
        assert built.transcode(name, wire).ok
        for length in range(len(wire)):
            result = built.transcode(name, wire[:length])
            assert result.decode_error != 0, (name, wire[:length].hex())


def test_encoder_reports_a_buffer_that_is_too_small(number_build):
    model = Model(number_build.schema)
    for name in ("demo.Scalars", "demo.Maps", "demo.Repeats", "demo.Outer", "legacy.v1.Record"):
        wire = model.canonical(name, max(SAMPLES[name], key=lambda v: len(model.canonical(name, v))))
        assert number_build.transcode(name, wire, capacity=len(wire)).output == wire
        for capacity in range(len(wire)):
            result = number_build.transcode(name, wire, capacity=capacity)
            assert result.decode_error == 0
            assert result.encode_error == number_build.errors["CborErrorOutOfMemory"], (name, capacity)
