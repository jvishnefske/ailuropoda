# ailuropoda

[![CI](https://github.com/jvishnefske/ailuropoda/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jvishnefske/ailuropoda/actions/workflows/ci.yml)
[![License: BSD-3-Clause](https://img.shields.io/badge/license-BSD--3--Clause-blue.svg)](LICENSE)

ailuropoda reads protobuf schemas (`.proto` files) and generates C code that
encodes and decodes the messages as [CBOR](https://www.rfc-editor.org/rfc/rfc8949)
with the [TinyCBOR](https://github.com/intel/tinycbor) library. For every
message it writes a C struct, and `init_`, `encode_` and `decode_` functions.

The protobuf schema is only the type definition language. The bytes on the
wire are CBOR, not the protobuf wire format, and no protobuf library is
needed on the device.

The generated code is meant for embedded targets: C99, fixed-size structs, no
dynamic allocation, bounds checked in both directions, deterministic output
(RFC 8949 section 4.2.1).

> Version 1.0 replaced the C-header front end of 0.x. If you used
> `ailuropoda your_structs.h`, read [Migrating from 0.x](#migrating-from-0x).

## Example

`examples/telemetry.proto`:

```proto
syntax = "proto3";

package telemetry;

import "ailuropoda.proto";

enum Status {
  STATUS_UNKNOWN = 0;
  STATUS_OK = 1;
  STATUS_FAULT = 2;
}

message Reading {
  uint32 sensor_id = 1;
  string label = 2 [(ailuropoda.field).max_length = 15];
  repeated float samples = 3 [(ailuropoda.field).max_count = 4];
  Status status = 4;
  optional int32 offset = 5;
}
```

```sh
ailuropoda examples/telemetry.proto --output-dir generated_cbor
```

writes `telemetry.cbor.h`, `telemetry.cbor.c`, the shared runtime
`ailuropoda_cbor.h` / `ailuropoda_cbor.c`, and a `CMakeLists.txt`. The header
contains:

```c
typedef enum telemetry_Status {
    telemetry_Status_STATUS_UNKNOWN = 0,
    telemetry_Status_STATUS_OK = 1,
    telemetry_Status_STATUS_FAULT = 2
} telemetry_Status;

typedef struct telemetry_Reading {
    uint32_t sensor_id;
    char label[16];
    size_t samples_count;
    float samples[4];
    telemetry_Status status;
    bool has_offset;
    int32_t offset;
} telemetry_Reading;

void init_telemetry_Reading(telemetry_Reading *msg);
CborError encode_telemetry_Reading(const telemetry_Reading *msg, CborEncoder *encoder);
CborError decode_telemetry_Reading(telemetry_Reading *msg, CborValue *it);
```

Using it (`examples/main.c`, shortened):

```c
telemetry_Reading reading, decoded;
init_telemetry_Reading(&reading);
reading.sensor_id = 7;
strcpy(reading.label, "boiler");
reading.samples_count = 2;
reading.samples[0] = 1.5f;
reading.samples[1] = -2.25f;
reading.status = telemetry_Status_STATUS_OK;

cbor_encoder_init(&encoder, buffer, sizeof(buffer), 0);
if (encode_telemetry_Reading(&reading, &encoder) != CborNoError) { /* handle */ }
size = cbor_encoder_get_buffer_size(&encoder, buffer);

cbor_parser_init(buffer, size, 0, &parser, &it);
if (decode_telemetry_Reading(&decoded, &it) != CborNoError) { /* handle */ }
```

The program prints the encoded bytes and the decoded struct:

```
a401070266626f696c65720382f93e00f9c0800401
sensor 7 "boiler": 2 samples, status 1, offset not set
```

In CBOR diagnostic notation that is `{1: 7, 2: "boiler", 3: [1.5, -2.25], 4: 1}`:
a map keyed by field number, 21 bytes. `offset` is absent because it was not
set. `make example` builds and runs this; a test checks that the output above
is what the program prints.

## Installation

```sh
pip install ailuropoda        # or: pipx install ailuropoda / uvx ailuropoda
```

Python 3.9 or later. The package depends on `protobuf`, `jinja2` and
`grpcio-tools`; the last one bundles a protobuf compiler, so no separate
`protoc` installation is needed.

The generated C code needs a C99 compiler and TinyCBOR. It is tested against
TinyCBOR 0.6.1 (nixpkgs) and compiled against the `libtinycbor-dev` package
of Ubuntu 24.04 in CI. It includes `<cbor.h>`, the path
TinyCBOR's pkg-config file sets up; define `AILUROPODA_TINYCBOR_HEADER`
(for example `-DAILUROPODA_TINYCBOR_HEADER='<tinycbor/cbor.h>'`) if your
copy is installed differently.

## Command line

```
ailuropoda [options] FILE.proto [FILE.proto ...]
```

| Option | Meaning |
|---|---|
| `-I DIR`, `--proto-path DIR` | directory to search for imports; repeatable. The directory of each input file is added automatically, and the directory holding `ailuropoda.proto` is always searched |
| `-o DIR`, `--output-dir DIR` | where to write (default `generated_cbor`) |
| `--keys number\|name\|json` | CBOR map keys: protobuf field numbers (default), field names, or JSON names |
| `--default-max-length N` | bound for `string` fields that carry no option |
| `--default-max-size N` | bound for `bytes` fields that carry no option |
| `--default-max-count N` | bound for `repeated` and `map` fields that carry no option |
| `--protoc PATH` | protobuf compiler to run |
| `--descriptor-set FILE` | read a `FileDescriptorSet` (written by `protoc --include_imports --descriptor_set_out`) instead of running protoc |
| `--no-cmake` | do not write `CMakeLists.txt` |
| `--print-proto-path` | print the directory that contains `ailuropoda.proto` |

Code is generated for the files named on the command line and for everything
they import, including well-known types such as
`google/protobuf/timestamp.proto`. Each `dir/name.proto` becomes
`dir/name.cbor.h` and `dir/name.cbor.c` under the output directory.

The schema is compiled by a real `protoc`, so imports, packages, nested
types, proto2, proto3 and editions are resolved by protobuf itself. The
compiler is the first of: `--protoc`, `$AILUROPODA_PROTOC`, `protoc` on
`PATH`, the one bundled with `grpcio-tools`. Edition 2023 needs protoc 27 or
later.

Exit status is 0 on success, 1 for a schema that cannot be generated (the
message names the field and what to change), 2 for a usage error.

## protoc plugin

The package also installs `protoc-gen-ailuropoda`, so protoc can drive the
generator like any other language plugin:

```sh
protoc -I. -I"$(ailuropoda --print-proto-path)" \
       --ailuropoda_out=generated_cbor \
       --ailuropoda_opt=keys=number,default_max_length=32 \
       telemetry.proto
```

Parameters for `--ailuropoda_opt`, comma separated: `keys=number|name|json`,
`default_max_length=N`, `default_max_size=N`, `default_max_count=N`, `cmake`
(also write `CMakeLists.txt`).

As with every protoc plugin, code is generated only for the files given on
the command line. List imported files as well (for example
`google/protobuf/timestamp.proto`) or the headers they would provide will be
missing.

## Capacities

C structs have a fixed size, so every `string`, `bytes`, `repeated` and `map`
field needs an upper bound. Set it in the schema:

```proto
import "ailuropoda.proto";

message Person {
  string name = 1 [(ailuropoda.field).max_length = 32];   // char name[33]
  bytes key = 2 [(ailuropoda.field).max_size = 16];
  repeated int32 scores = 3 [(ailuropoda.field).max_count = 8];
  map<string, string> tags = 4 [(ailuropoda.field) = { max_count: 4 max_length: 12 }];
}
```

or give a default on the command line. A field with neither fails generation:

```
ailuropoda: error: Person.name: string has no bound: set [(ailuropoda.field).max_length = N] or pass --default-max-length
```

nanopb's `(nanopb).max_size`, `max_length` and `max_count` options are
accepted too. At run time, input that exceeds a bound is rejected with an
error; nothing is truncated and nothing is written past the storage.

## Mapping in brief

The full specification, including decoder behaviour and error codes, is
[docs/mapping.md](docs/mapping.md).

| Protobuf | C | CBOR |
|---|---|---|
| message | `typedef struct pkg_Msg` | map; key = field number (or name) |
| `int32` `sint32` `sfixed32` / `int64` ... | `int32_t` / `int64_t` | integer |
| `uint32` `fixed32` / `uint64` `fixed64` | `uint32_t` / `uint64_t` | unsigned integer |
| `float`, `double` | `float`, `double` | float in the shortest exact form (16, 32 or 64 bit) |
| `bool` | `bool` | true / false |
| `string` | `char name[max_length + 1]` | text string |
| `bytes` | `struct { size_t size; uint8_t bytes[max_size]; }` | byte string |
| enum | `typedef enum pkg_Enum` | integer |
| message field | nested struct, `bool has_name` | nested map |
| `optional` / presence | `bool has_name` | entry present or absent |
| `repeated` | `size_t name_count; T name[max_count]` | array |
| `map<K, V>` | `size_t name_count; struct { K key; V value; } name[max_count]` | map, keys sorted |
| `oneof o` | `which_o` discriminant and `union o` | the selected member's entry |
| proto2 `required` | plain member | always written; decoder reports it missing |
| `Timestamp`, `Duration`, wrappers | ordinary structs | ordinary maps |

Fields without presence are not written when they hold the zero value, as in
protobuf. Decoders skip unknown keys, so fields can be added to a schema
without breaking deployed decoders.

Not supported, and rejected with a message: recursive message types,
`google.protobuf.Any`, `Struct`, `Value`, `ListValue`. Extensions and
services are ignored. See [docs/mapping.md](docs/mapping.md#8-not-supported).

## Building the generated code

With CMake, add the output directory and link the library target:

```cmake
add_subdirectory(generated_cbor)
target_link_libraries(your_app PRIVATE cbor_generated)
```

The generated `CMakeLists.txt` links TinyCBOR through an existing `tinycbor`
target if your project defines one, otherwise it finds it with pkg-config.

Without CMake, compile every generated `.c` file with the output directory on
the include path:

```sh
cc -std=c99 -Igenerated_cbor $(pkg-config --cflags tinycbor) -c generated_cbor/*.c
```

The generated code compiles cleanly with
`-Wall -Wextra -Werror -Wpedantic -Wshadow -Wconversion` (GCC 15) and its
headers are usable from C++.

All functions return TinyCBOR's `CborError`; `CborNoError` is 0. The decoder
leaves the iterator after the message and does not check for trailing bytes.
There are no JSON conversion helpers: the README of 0.x mentioned
`cbor2json` / `json2cbor`, but the package never contained them. TinyCBOR's
own `cbor_value_to_json` works on the encoded bytes.

## Migrating from 0.x

Versions up to 0.2 took a C header and generated functions for the structs in
it. That front end is gone; there is no compatibility mode.

| | 0.x | 1.0 |
|---|---|---|
| Input | C header parsed with pycparser | `.proto` files compiled by protoc |
| Structs | written by you | generated |
| Output files | `cbor_generated.h/.c` | `<name>.cbor.h/.c` per proto file, plus `ailuropoda_cbor.h/.c` |
| Functions | `bool encode_X(const struct X *, CborEncoder *)` | `CborError encode_pkg_X(const pkg_X *, CborEncoder *)` |
| Map keys | member names (text) | field numbers; `--keys name` for text |
| Wire data | every member always written, floats fixed width | zero values omitted, shortest floats, sorted keys |

To port a header, write each struct as a message, give every member a field
number, and add `max_length` / `max_count` options where the header had array
sizes. The encoded data differs as well (last rows of the table), so
encoders and decoders have to move to 1.0 together.

## Development

The repository pins its tools with Nix:

```sh
nix develop -c make test       # unit tests and C integration tests
nix develop -c make coverage   # with the coverage floor
nix develop -c make lint format-check
nix develop -c make example
```

The integration tests generate code for the schemas in `tests/protos`,
compile it with warnings as errors under AddressSanitizer and UBSan, and
compare its output byte for byte with a reference model built on
[cbor2](https://github.com/agronholm/cbor2), in both directions; a
hypothesis-based test feeds the decoders random valid messages and mutated
bytes. [design.md](design.md) lists the requirements and the tests behind
each.

## License

BSD 3-Clause. See [LICENSE](LICENSE).
