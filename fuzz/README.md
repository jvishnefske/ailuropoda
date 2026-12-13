# Fuzzing the generated decoders

libFuzzer targets, built with AddressSanitizer and UBSan, for the C that
ailuropoda generates from the test schemas (`tests/protos`, the same set the
integration tests build). They complement the hypothesis tests in
`tests/integration/test_fuzz.py` with coverage-guided search.

| target | what it builds |
| --- | --- |
| `decode_number` | every test message, `--keys number` |
| `decode_name` | every test message, `--keys name` |

Input: one selector byte (message type, modulo the number of types, in
sorted C-name order), then CBOR bytes. The harness (`harness.c.in`)
copies the bytes into a heap block of exactly their length, calls
`cbor_parser_init` and `decode_<T>` into a heap block of exactly
`sizeof(T)` pre-filled with `0xa5`, and on success checks the same
oracle as `test_mutated_bytes_never_break_the_decoder`:

* the decoded message encodes;
* the encoding is valid CBOR (`cbor_value_validate`, strict mode);
* it decodes again, consuming every byte, and re-encodes to the same
  bytes.

Any sanitizer report, abort or leak is a failure. TinyCBOR is compiled
from source into each target so its parser is instrumented as well.

## Running

You need clang with libFuzzer (on Debian/Ubuntu: `clang` and
`libclang-rt-<version>-dev`) and a TinyCBOR source tree; CI uses v0.6.1,
the version flake.lock pins for the other jobs:

```sh
git clone https://github.com/intel/tinycbor third_party/tinycbor
git -C third_party/tinycbor checkout c0aad2fb2137a31b9845fbaae3653540c410f215
make fuzz                 # builds both targets, FUZZ_SECONDS=60 each
```

or by hand:

```sh
python fuzz/targets.py --tinycbor third_party/tinycbor --keys number
mkdir -p fuzz/work/decode_number
./fuzz/build/fuzz_decode_number -max_total_time=300 \
  -artifact_prefix=fuzz/artifacts/decode_number- \
  fuzz/work/decode_number fuzz/corpus/decode_number
```

`fuzz/corpus/decode_<keys>/` holds one seed per value in
`tests/samples.py` (selector byte + canonical encoding);
`python fuzz/targets.py --tinycbor ... --seeds` regenerates them (needs
`cbor2`). New inputs go to `fuzz/work/` (git-ignored). Replay a crash with
`./fuzz/build/fuzz_decode_<keys> fuzz/artifacts/<file>`.

CI: `.github/workflows/fuzz.yml` runs both targets for 60 s on pull
requests and pushes to main, 600 s nightly, and any length by
`workflow_dispatch`; crashing inputs are uploaded as artifacts.
