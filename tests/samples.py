"""Message values used by the round-trip tests, as {field name: value} dicts.

Every list covers a mapping rule; together they touch every field of every
test schema. Floats declared ``float`` hold values exactly representable in
32 bits.
"""

import math

I32 = (-(2**31), 2**31 - 1)
I64 = (-(2**63), 2**63 - 1)
POINT = {"x": 3, "y": -4}

SAMPLES = {
    "common.Point": [{}, {"x": 1, "y": -2}, {"x": I32[0], "y": I32[1]}, {"x": 0, "y": 0}],
    "demo.Scalars": [
        {},
        {
            "f_int32": I32[0],
            "f_int64": I64[0],
            "f_uint32": 2**32 - 1,
            "f_uint64": 2**64 - 1,
            "f_sint32": I32[1],
            "f_sint64": I64[1],
            "f_fixed32": 1,
            "f_fixed64": 2**63,
            "f_sfixed32": -1,
            "f_sfixed64": -(2**40),
            "f_float": 1.5,
            "f_double": 0.1,
            "f_bool": True,
            "f_string": "sixteen bytes!!!",
            "f_bytes": bytes(range(8)),
            "f_enum": -3,
            "f_far": 23,
        },
        # explicit zero values are decoded and then not re-encoded
        {"f_int32": 0, "f_uint64": 0, "f_float": 0.0, "f_double": 0.0, "f_bool": False, "f_string": "", "f_bytes": b""},
        # negative zero and NaN are not the default value
        {"f_float": -0.0, "f_double": math.nan},
        {"f_float": math.inf, "f_double": -math.inf},
        # shortest float form: half, single, double
        {"f_float": 65504.0, "f_double": 65504.0},
        {"f_float": 3.4028234663852886e38, "f_double": 3.4028234663852886e38},
        {"f_float": 5.960464477539063e-08, "f_double": 1e300},
        {"f_double": 16777217.0, "f_float": 16777216.0},
        {"f_string": "h\u00e9llo \u4e16\u754c \U0001f600"[:9], "f_enum": 2},
        {"f_int32": 24, "f_int64": 256, "f_uint32": 65536, "f_uint64": 2**32, "f_sint32": -25, "f_sint64": -257},
    ],
    "demo.Optionals": [
        {},
        {
            "o_int32": 0,
            "o_uint64": 0,
            "o_double": 0.0,
            "o_float": 0.0,
            "o_bool": False,
            "o_string": "",
            "o_bytes": b"",
            "o_enum": 0,
            "o_point": {},
        },
        {
            "o_int32": -5,
            "o_uint64": 7,
            "o_double": 2.5,
            "o_float": -1.25,
            "o_bool": True,
            "o_string": "eight ch",
            "o_bytes": b"\x00\xff\x00\xff",
            "o_enum": 1,
            "o_point": POINT,
        },
    ],
    "demo.Repeats": [
        {},
        {"r_int32": [], "r_string": [], "r_point": []},
        {
            "r_int32": [1, -1, I32[0], I32[1]],
            "r_string": ["", "abc", "sixsix"],
            "r_bytes": [b"", b"\x01\x02\x03"],
            "r_point": [{}, POINT, {"x": 9}],
            "r_enum": [0, 2, -3],
            "r_double": [0.0, 1.5, 1e-9],
            "r_bool": [True, False, True],
            "r_uint64": [0, 2**64 - 1],
        },
    ],
    "demo.Maps": [
        {},
        {"by_name": {}, "points": {}},
        {
            "by_name": {"zz": 1, "a": 2, "abcde": 3, "b": -4},
            "by_id": {24: "c", -1: "b", 1: "a", -25: "sixsix"},
            "points": {I64[0]: POINT, 0: {}, I64[1]: {"y": 1}},
            "flags": {True: b"\x01", False: b""},
            "weights": {2**64 - 1: 0.5, 0: 0.0, 256: -1e10},
            "colors": {-7: 1, 7: 2, 0: 0},
            "labels": {"abc": "eightch!", "": "", "ab": "x"},
        },
    ],
    "demo.Choice": [
        {},
        {"number": 0},
        {"number": -9, "after": 3},
        {"text": "hello"},
        {"text": ""},
        {"point": POINT},
        {"blob": b"\x01\x02"},
        {"color": 2},
        {"ratio": 0.25, "after": -1},
        {"flag": False},
    ],
    "demo.Outer": [
        {},
        {
            "inner": {"mode": 1, "level": 7},
            "inners": [{}, {"mode": 1}],
            "created": {"seconds": 1700000000, "nanos": 999999999},
            "ttl": {"seconds": -5, "nanos": -1},
            "boxed": {"value": 0},
            "nothing": {},
            "choice": {"point": {"x": 1}, "after": 2},
        },
    ],
    "demo.Empty": [{}],
    "demo.Keywords": [{"int": 5, "default": True, "class": "abcd"}],
    "google.protobuf.Timestamp": [{"seconds": 1700000000, "nanos": 5}],
    "google.protobuf.UInt64Value": [{"value": 2**64 - 1}],
    "legacy.v1.Header": [{"version": 0, "name": ""}, {"version": 3, "name": "abc", "level": 2}],
    "legacy.v1.Record": [
        {"header": {"version": 1, "name": "n"}},
        {
            "header": {"version": 2, "name": "eight ch", "level": 1},
            "count": 0,
            "unit": "",
            "magic": b"",
            "scale": 0.0,
            "gain": 0.0,
            "enabled": False,
            "level": 1,
            "big": 0,
            "small": 0,
            "lowest": 0,
            "offset": 0.0,
            "samples": [I64[0], 0, I64[1]],
            "extra": {"code": -1},
            "plain": 0,
        },
    ],
    "ed.Edition": [
        {"required": 0},
        {
            "explicit": 0,
            "implicit": 0,
            "required": 9,
            "with_default": 0,
            "open": 1,
            "closed": 2,
            "delimited": {"n": 0},
            "text": "abcd",
        },
        {"implicit": 5, "required": -1},
    ],
    "nano.Sample": [
        {},
        {"label": "eleven byte", "title": "12345", "payload": b"\x00" * 6, "values": [1, 2, 3, 4, 5], "plain": 1},
    ],
}
