# Mapping: protobuf schema -> C types -> CBOR

This document is the specification of what ailuropoda generates. Every rule
names the test that checks it against compiled C code. Key words: a
*message value* is one instance of a protobuf message; *capacity* is the
fixed amount of storage the C struct reserves for a field.

The generated code uses [TinyCBOR](https://github.com/intel/tinycbor)
(`CborEncoder`, `CborValue`), never allocates memory, and returns TinyCBOR's
`CborError`.

## 1. Files and names

| Protobuf | Generated |
|---|---|
| `dir/name.proto` | `dir/name.cbor.h`, `dir/name.cbor.c` |
| every run | `ailuropoda_cbor.h`, `ailuropoda_cbor.c` (shared runtime helpers) |
| CLI run, unless `--no-cmake` | `CMakeLists.txt` (static library target `cbor_generated`) |
| `import "other.proto"` | `#include "other.cbor.h"` |
| package `a.b`, message `M`, nested message `N` | `typedef struct a_b_M_N { ... } a_b_M_N;` |
| enum `a.b.E` with value `V` | `typedef enum a_b_E { a_b_E_V = n } a_b_E;` and `bool a_b_E_is_valid(int32_t)` |
| field `name` | member `name`; a C or C++ keyword gets a trailing underscore (`int_`) |

Include paths are relative to the output directory: compile with `-I<output dir>`.

For each message type `T` (C name):

```c
void      init_T(T *msg);                               /* zero, then proto2/editions defaults */
CborError encode_T(const T *msg, CborEncoder *encoder);
CborError decode_T(T *msg, CborValue *it);              /* calls init_T first */
```

Generation fails if two protobuf names produce the same C identifier
(`a.B_C` and `a.B.C`), or if two fields of one message produce the same
member name (`repeated int32 x` makes `x_count`, which collides with a field
called `x_count`).

## 2. A message is a CBOR map

A message value is encoded as one definite-length CBOR map with one entry per
*present* field.

**Keys.** By default the key is the protobuf **field number** as an unsigned
integer. Field numbers are what protobuf itself puts on the wire: they are
compact (one byte up to 23) and stay valid when a field is renamed.
`--keys name` uses the field name as a text string and `--keys json` uses the
protobuf JSON name (`lowerCamelCase`); both are readable in a CBOR dump but
break when a field is renamed. One key mode applies to a whole generator run;
encoder and decoder must be generated with the same mode.

**Order.** Entries are written in the deterministic order of RFC 8949
section 4.2.1 (bytewise order of the encoded keys): ascending field number,
or for text keys shorter names first and then bytewise. The order is fixed
when the code is generated.

**Which fields are present:**

| Field kind | C members | Entry is written when |
|---|---|---|
| singular scalar/enum without presence (proto3 default, editions `IMPLICIT`) | `T name;` | the value is not the zero value (`0`, `false`, `""`, empty bytes, `+0.0`) |
| `optional`, proto2 `optional`, editions `EXPLICIT`, every singular message field | `bool has_name; T name;` | `has_name` is true, even for a zero value |
| proto2 `required`, editions `LEGACY_REQUIRED` | `T name;` | always |
| `repeated` | `size_t name_count; T name[max_count];` | `name_count != 0` |
| `map<K, V>` | `size_t name_count; struct { K key; V value; } name[max_count];` | `name_count != 0` |
| member of `oneof o` | `<Msg>_o_case which_o; union { ... } o;` | `which_o` selects it, even for a zero value |

`-0.0` and NaN are not the zero value and are written.

**Decoding** accepts the entries in any order and both definite and
indefinite lengths. It then:

- skips entries whose key is not a known field (any key type, any value,
  including nested containers and tags), so a newer schema can add fields;
- returns `CborErrorDuplicateObjectKeys` if a field occurs twice, or if two
  members of the same oneof occur;
- returns `CborErrorTooFewItems` if a required field is missing;
- leaves absent fields at the value `init_T` gave them.

After an error the contents of `*msg` are unspecified. The decoder does not
look at bytes after the map; use `cbor_value_get_next_byte` to detect
trailing data.

Tests: `tests/integration/test_roundtrip.py` (`test_sample_round_trips_through_c`,
`test_golden_bytes_*`, `test_unknown_keys_*`, `test_invalid_input_is_rejected`,
`test_malformed_bytes_are_rejected`).

## 3. Scalar types

| Protobuf type | C type | CBOR encoding | Decoder accepts |
|---|---|---|---|
| `int32`, `sint32`, `sfixed32` | `int32_t` | integer (major type 0 or 1), shortest form | integers in range |
| `int64`, `sint64`, `sfixed64` | `int64_t` | integer, shortest form | integers in range |
| `uint32`, `fixed32` | `uint32_t` | unsigned integer, shortest form | non-negative integers in range |
| `uint64`, `fixed64` | `uint64_t` | unsigned integer, shortest form | non-negative integers |
| `float` | `float` | float, shortest form (see below) | half, single, double |
| `double` | `double` | float, shortest form | half, single, double |
| `bool` | `bool` | `true` / `false` | booleans |
| `string` | `char name[max_length + 1]`, NUL-terminated | text string | text strings of at most `max_length` bytes |
| `bytes` | `struct { size_t size; uint8_t bytes[max_size]; }` | byte string | byte strings of at most `max_size` bytes |
| enum | the generated C `enum` | integer: the enum value's number | integers that are a declared value |

The protobuf wire-format variants (`sint*`, `fixed*`, `sfixed*`) only differ
in protobuf's own encoding; in CBOR they are plain integers.

**Integers.** A value outside the range of the C type is rejected with
`CborErrorDataTooLarge`. A float where an integer is expected (or the
reverse) is `CborErrorIllegalType`; no conversion is attempted.

**Floating point.** Both `float` and `double` fields are written in the
shortest of the 16-bit, 32-bit and 64-bit forms that represents the value
exactly (RFC 8949 section 4.2.1 preferred serialization, required for
deterministic encoding). Every NaN is written as `0xf97e00`; NaN payloads are
not preserved. The decoder accepts all three widths for both field types. A
`float` field given a 64-bit value rounds it to nearest; a finite value
outside the `float` range is `CborErrorDataTooLarge`.

**Strings.** Stored as NUL-terminated UTF-8. The decoder rejects text that
contains a NUL character (`CborErrorImproperValue`, since the C string could
not represent it), text that is not valid UTF-8
(`CborErrorInvalidUtf8TextString`) and text longer than `max_length`
(`CborErrorDataTooLarge`). The encoder returns `CborErrorDataTooLarge` if the
array holds no terminator and `CborErrorInvalidUtf8TextString` for invalid
UTF-8, so it never emits a malformed text string.

**Enums.** A number that is not a declared value is rejected with
`CborErrorImproperValue` by both the encoder and the decoder, for open
(proto3) and closed (proto2) enums alike. This is stricter than protobuf,
where open enums keep unknown numbers: a C `enum` object cannot portably hold
them. Adding an enum value therefore requires regenerating every decoder that
may receive it. Aliases (`allow_alias`) share one number.

Tests: `test_shortest_float_form_for_float_and_double_fields`,
`test_double_field_keeps_values_that_need_64_bits`,
`test_half_and_single_precision_input_is_accepted_for_both_widths`,
`test_invalid_input_is_rejected`, `tests/integration/c/test_api.c`.

## 4. Composite fields

**Message fields** are nested structs encoded as nested maps. A singular
message field always has a `has_` flag (unless required).

**Repeated fields** are CBOR arrays in element order. Elements may be of any
type, including strings, bytes and messages. Protobuf's packed/unpacked
distinction does not exist in CBOR.

**Map fields** are CBOR maps. The key is encoded as its scalar type (integer,
boolean or text string); protobuf allows only those as map keys. The struct
holds the entries in any order; the encoder writes them in the deterministic
order of RFC 8949 (integers: 0, 1, 2, ... then -1, -2, ...; booleans: false,
true; text: shorter first, then bytewise) using an O(n^2) selection without
modifying the struct. A struct that holds the same key twice is not encoded
(`CborErrorMapKeysNotUnique`), and the decoder rejects a repeated key
(`CborErrorDuplicateObjectKeys`). Decoded entries are stored in the order
they arrive.

**Oneof.** A `oneof o` becomes a discriminant `which_o` and a union `o`. The
discriminant is an enum `<Msg>_o_case` whose constants are
`<Msg>_o_NOT_SET = 0` and `<Msg>_o_<member> = <field number>`. Only the
selected member is encoded, as an ordinary entry of the enclosing map (as in
protobuf, the oneof itself has no representation). A discriminant that names
no member is `CborErrorImproperValue`.

**Default values.** `init_T` zeroes the struct and then assigns proto2 /
editions `[default = ...]` values and, for closed enums, the first declared
value. A field that is absent from the input therefore reads as its default
with `has_` false, as in protobuf. Defaults of oneof members are ignored.

**Reserved fields and names** produce nothing. **Groups** (proto2) and
editions `DELIMITED` fields are ordinary nested messages. **Extensions**
(`extend Msg { ... }`) are not part of the struct; a warning is printed.
**Services** are ignored.

**Recursive message types** (directly or through other messages, repeated
fields, maps or oneofs) have no fixed-size representation and are rejected at
generation time with the cycle spelled out.

Tests: `test_frontend.py` (`test_*recursive*`, `test_proto2_*`,
`test_editions_*`), `tests/integration/c/test_api.c` (`test_maps`,
`test_oneof`, `test_proto2_defaults_and_required`, `test_editions`).

## 5. Capacities

C has no dynamic containers, so every string, bytes, repeated and map field
needs a bound. They come from field options declared in
[`ailuropoda.proto`](../src/ailuropoda/proto/ailuropoda.proto):

```proto
import "ailuropoda.proto";

message Person {
  string name = 1 [(ailuropoda.field).max_length = 32];   // char name[33]
  bytes key = 2 [(ailuropoda.field).max_size = 16];
  repeated int32 scores = 3 [(ailuropoda.field).max_count = 8];
  repeated string tags = 4 [(ailuropoda.field) = { max_count: 4 max_length: 12 }];
  map<string, bytes> blobs = 5
      [(ailuropoda.field) = { max_count: 4 max_key_length: 8 max_size: 64 }];
}
```

| Option | Applies to | Meaning |
|---|---|---|
| `max_length` | `string` (also as repeated element, map key or map value) | maximum UTF-8 length in bytes, without the terminating NUL |
| `max_size` | `bytes` (also as repeated element or map value) | maximum length in bytes |
| `max_count` | `repeated`, `map` | maximum number of elements or entries |
| `max_key_length` | `map` with `string` keys | overrides `max_length` for the key |

Resolution order: the field's `(ailuropoda.field)` option, then its
`(nanopb)` option, then the generator default (`--default-max-length`,
`--default-max-size`, `--default-max-count`). **A field with no bound from
any of these fails generation** with a message naming the field and the
option to set. An option on a field it cannot apply to, a bound of zero, and
a default value that does not fit are errors as well.

nanopb's options are read when the schema imports `nanopb.proto`:
`max_count`, `max_length`, `max_size` on `bytes`, and `max_size` on `string`,
which nanopb defines as the array size including the NUL (so it maps to
`max_length = max_size - 1`). Other nanopb options are ignored.

The extension number of `(ailuropoda.field)` is 50917, in the range protobuf
reserves for private use; it is not registered in the global registry.

Bounds are enforced at run time in both directions: the decoder returns
`CborErrorDataTooLarge` (string, bytes) or `CborErrorTooManyItems` (repeated,
map) instead of writing past the storage, and the encoder returns the same
errors for a struct whose counts or sizes exceed the capacity.

Tests: `test_frontend.py` (`test_unbounded_field_is_rejected`,
`test_misused_option_is_rejected`, `test_nanopb_options_are_accepted`,
`test_cli_defaults_bound_fields_without_options`), `test_roundtrip.py`
(`test_invalid_input_is_rejected`, `test_strings_at_exact_capacity_are_accepted`).

## 6. Well-known types

| Type | Mapping |
|---|---|
| `Timestamp`, `Duration` | ordinary messages: `{1: seconds, 2: nanos}`. CBOR tag 1 is deliberately not used: it cannot carry nanoseconds without loss |
| `Int32Value`, `Int64Value`, `UInt32Value`, `UInt64Value`, `FloatValue`, `DoubleValue`, `BoolValue` | ordinary messages: `{1: value}` |
| `StringValue`, `BytesValue`, `FieldMask` | ordinary messages; they need `--default-max-length` / `--default-max-size` / `--default-max-count` because options cannot be attached to them |
| `Empty` | ordinary message: `{}` |
| `Any`, `Struct`, `Value`, `ListValue` | rejected: `Any` carries protobuf-encoded bytes of an arbitrary type; the others are dynamically typed and recursive |

When a file is only imported, a message in it that cannot be generated and
that nothing requested uses is left out of the generated header with a
comment (so importing `wrappers.proto` for `Int32Value` does not require a
bound for `StringValue`). If it is used, generation fails.

Tests: `test_frontend.py` (`test_well_known_timestamp_is_a_plain_message`,
`test_unsupported_well_known_type_is_rejected`,
`test_unbounded_message_in_an_import_*`), `GOLDEN` in `test_roundtrip.py`.

## 7. Error codes

| `CborError` | Returned by | Meaning |
|---|---|---|
| `CborErrorIllegalType` | decoder | an item has the wrong CBOR type for its field (including tagged or null values) |
| `CborErrorDataTooLarge` | both | integer out of range; string or bytes over capacity; unterminated string in a struct |
| `CborErrorTooManyItems` | both | repeated or map field over `max_count` |
| `CborErrorTooFewItems` | decoder | a required field is missing |
| `CborErrorDuplicateObjectKeys` | decoder | a field, a map key, or a second member of a oneof occurs twice |
| `CborErrorMapKeysNotUnique` | encoder | a map field in the struct holds the same key twice |
| `CborErrorImproperValue` | both | undeclared enum number; NUL inside a string; invalid oneof discriminant |
| `CborErrorInvalidUtf8TextString` | both | a string is not valid UTF-8 |
| `CborErrorUnexpectedEOF` and other TinyCBOR parser errors | decoder | truncated or malformed input |
| `CborErrorOutOfMemory` | encoder | the output buffer is too small. The encoder stops at the first error, so `cbor_encoder_get_extra_bytes_needed` is not meaningful afterwards |

## 8. Not supported

- Recursive message types; `Any`, `Struct`, `Value`, `ListValue`.
- Extensions and services (ignored), custom options other than the capacity options.
- Unknown-field preservation: skipped entries are dropped, not re-emitted.
- Open-enum unknown values (section 3).
- A validating decoder for deterministic encoding: the decoder accepts any
  key order and non-shortest forms, and the encoder always writes the
  deterministic form.
- Dynamic allocation, pointer fields, and callbacks for streaming large fields.
- A compile-time constant for the maximum encoded size of a message.
