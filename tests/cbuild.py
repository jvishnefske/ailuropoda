"""Build the generated C against TinyCBOR and talk to it from Python.

``build_all(keys, directory)`` generates code for every test schema, compiles it with
warnings as errors under AddressSanitizer and UBSan, and links a harness
program. The harness reads requests on stdin: decode CBOR bytes into a
heap-allocated struct of exactly sizeof(T) (so the sanitizer sees any write
past it), re-encode the struct, and reply with the status codes and bytes.
"""

from __future__ import annotations

import os
import shlex
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ailuropoda.cgen import generate
from ailuropoda.cli import write_outputs
from ailuropoda.frontend import load_proto_files
from support import PROTOS, SCHEMA_FILES

WARNINGS = ["-Wall", "-Wextra", "-Werror", "-Wpedantic", "-Wshadow", "-Wconversion"]
SANITIZE = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer", "-g"]

# `make coverage` sets AILUROPODA_C_COVERAGE: every C build then has gcov instrumentation, and
# the runtime is compiled from its source in the package (byte for byte what write_outputs
# copies out), so gcovr can attribute its coverage to src/ailuropoda/runtime/.
C_COVERAGE = ["--coverage"] if os.environ.get("AILUROPODA_C_COVERAGE") else []
RUNTIME_SOURCE = Path(__file__).resolve().parent.parent / "src" / "ailuropoda" / "runtime"

# CborError constants the tests refer to; their values are read from the
# installed TinyCBOR by a small C program, not hard-coded.
ERROR_NAMES = [
    "CborErrorUnexpectedEOF",
    "CborErrorIllegalType",
    "CborErrorDuplicateObjectKeys",
    "CborErrorInvalidUtf8TextString",
    "CborErrorImproperValue",
    "CborErrorMapKeysNotUnique",
    "CborErrorTooManyItems",
    "CborErrorTooFewItems",
    "CborErrorDataTooLarge",
    "CborErrorOutOfMemory",
]

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
%(includes)s

typedef CborError (*decode_fn)(void *, CborValue *);
typedef CborError (*encode_fn)(const void *, CborEncoder *);

#define CODEC(T) \
    static CborError dec_##T(void *m, CborValue *it) { return decode_##T((T *)m, it); } \
    static CborError enc_##T(const void *m, CborEncoder *e) { return encode_##T((const T *)m, e); }
%(codecs)s

static const struct codec {
    const char *name;
    size_t size;
    decode_fn decode;
    encode_fn encode;
} codecs[] = {
%(table)s
};

static void read_exact(void *buffer, size_t size)
{
    if (size != 0 && fread(buffer, 1, size, stdin) != size) {
        exit(0); /* the test closed the pipe */
    }
}

int main(void)
{
    for (;;) {
        unsigned char name_length;
        char name[256];
        uint32_t sizes[2]; /* input length, output capacity */
        uint32_t reply[4] = {0, 0, 0, 0}; /* decode error, encode error, bytes consumed, output length */
        const struct codec *codec = NULL;
        uint8_t *input;
        uint8_t *output;
        void *msg;
        CborParser parser;
        CborValue it;
        size_t i;

        read_exact(&name_length, 1);
        read_exact(name, name_length);
        name[name_length] = '\0';
        read_exact(sizes, sizeof(sizes));
        for (i = 0; i < sizeof(codecs) / sizeof(codecs[0]); ++i) {
            if (strcmp(codecs[i].name, name) == 0) {
                codec = &codecs[i];
            }
        }
        if (codec == NULL) {
            fprintf(stderr, "harness: unknown type %%s\n", name);
            return 3;
        }
        input = (uint8_t *)malloc(sizes[0]);
        output = (uint8_t *)malloc(sizes[1]);
        msg = malloc(codec->size);
        read_exact(input, sizes[0]);
        memset(msg, 0xa5, codec->size); /* the decoder must initialise everything it reads back */

        reply[0] = (uint32_t)cbor_parser_init(input, sizes[0], 0, &parser, &it);
        if (reply[0] == 0) {
            reply[0] = (uint32_t)codec->decode(msg, &it);
        }
        if (reply[0] == 0) {
            CborEncoder encoder;
            reply[2] = (uint32_t)(cbor_value_get_next_byte(&it) - input);
            cbor_encoder_init(&encoder, output, sizes[1], 0);
            reply[1] = (uint32_t)codec->encode(msg, &encoder);
            if (reply[1] == 0) {
                reply[3] = (uint32_t)cbor_encoder_get_buffer_size(&encoder, output);
            }
        }
        fwrite(reply, sizeof(reply), 1, stdout);
        fwrite(output, 1, reply[3], stdout);
        fflush(stdout);
        free(msg);
        free(output);
        free(input);
    }
}
"""


def tinycbor_flags(which: str) -> list[str]:
    return shlex.split(
        subprocess.run(["pkg-config", which, "tinycbor"], check=True, capture_output=True, text=True).stdout
    )


def run(argv: list[str], **kwargs) -> subprocess.CompletedProcess:
    result = subprocess.run(argv, capture_output=True, text=True, **kwargs)
    assert result.returncode == 0, f"{shlex.join(map(str, argv))}\n{result.stdout}\n{result.stderr}"
    return result


@dataclass
class Result:
    decode_error: int
    encode_error: int
    consumed: int
    output: bytes

    @property
    def ok(self) -> bool:
        return self.decode_error == 0 and self.encode_error == 0


class Harness:
    def __init__(self, executable: Path):
        environment = dict(os.environ, ASAN_OPTIONS="detect_leaks=1", UBSAN_OPTIONS="print_stacktrace=1")
        self.process = subprocess.Popen(
            [str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment
        )

    def transcode(self, type_name: str, data: bytes, capacity: int = 4096) -> Result:
        """Decode ``data`` as ``type_name`` (a C type name) and encode the struct again."""
        name = type_name.encode()
        request = bytes([len(name)]) + name + struct.pack("=II", len(data), capacity) + data
        try:
            self.process.stdin.write(request)
            self.process.stdin.flush()
            reply = self._read(16)
            decode_error, encode_error, consumed, length = struct.unpack("=IIII", reply)
            return Result(decode_error, encode_error, consumed, self._read(length))
        except (BrokenPipeError, EOFError):
            self.process.wait()
            report = self.process.stderr.read().decode(errors="replace")
            raise AssertionError(f"harness died on {type_name} {data.hex()}:\n{report}") from None

    def _read(self, size: int) -> bytes:
        data = self.process.stdout.read(size)
        if len(data) != size:
            raise EOFError
        return data

    def close(self) -> None:
        self.process.stdin.close()
        self.process.wait(timeout=30)
        report = self.process.stderr.read().decode(errors="replace")
        assert self.process.returncode == 0, report  # LeakSanitizer reports at exit


@dataclass
class Build:
    keys: str
    schema: object
    directory: Path
    objects: list[Path]
    harness: Harness
    errors: dict[str, int]

    def transcode(self, message: str, data: bytes, capacity: int = 4096) -> Result:
        """``message`` is a protobuf full name such as ``demo.Scalars``."""
        return self.harness.transcode(self.schema.messages[message].c_name, data, capacity)


def error_codes(directory: Path) -> dict[str, int]:
    lines = "".join(f'    printf("{name} %u\\n", (unsigned){name});\n' for name in ERROR_NAMES)
    source = directory / "errors.c"
    source.write_text(f"#include <stdio.h>\n#include <cbor.h>\nint main(void)\n{{\n{lines}    return 0;\n}}\n")
    run(["gcc", *tinycbor_flags("--cflags"), source, "-o", directory / "errors"])
    output = run([directory / "errors"]).stdout
    return {name: int(value) for name, value in (line.split() for line in output.splitlines())}


def compile_c(source: Path, output: Path, include: Path, extra: list[str] = ()) -> None:
    run(
        [
            "gcc",
            "-std=c99",
            *WARNINGS,
            *SANITIZE,
            *C_COVERAGE,
            *extra,
            f"-I{include}",
            *tinycbor_flags("--cflags"),
            "-c",
            source,
            "-o",
            output,
        ]
    )


def link(objects: list[Path], output: Path) -> None:
    run(["gcc", *SANITIZE, *C_COVERAGE, *objects, *tinycbor_flags("--libs"), "-o", output])


def c_source(directory: Path, name: str) -> Path:
    """The file to compile for generated output ``name``: the runtime's package source when
    measuring C coverage, otherwise what was written to ``directory``."""
    written = directory / name
    packaged = RUNTIME_SOURCE / name
    if C_COVERAGE and packaged.is_file():
        assert packaged.read_bytes() == written.read_bytes(), f"{name} differs from the packaged runtime"
        return packaged
    return written


def build_all(keys: str, directory: Path) -> Build:
    """Generate, compile (warnings as errors, sanitizers) and start the harness."""
    schema = load_proto_files([PROTOS / name for name in SCHEMA_FILES], [PROTOS])
    outputs = generate(schema, keys)
    write_outputs(outputs, directory)

    objects = []
    for name in sorted(outputs):
        if name.endswith(".c"):
            target = directory / (name.replace("/", "_") + ".o")
            compile_c(c_source(directory, name), target, directory)
            objects.append(target)

    types = sorted(m.c_name for m in schema.messages.values())
    source = HARNESS % {
        "includes": "\n".join(f'#include "{n}"' for n in sorted(outputs) if n.endswith(".cbor.h")),
        "codecs": "\n".join(f"CODEC({t})" for t in types),
        "table": "\n".join(f'    {{"{t}", sizeof({t}), dec_{t}, enc_{t}}},' for t in types),
    }
    (directory / "harness.c").write_text(source)
    compile_c(directory / "harness.c", directory / "harness.o", directory)
    link([*objects, directory / "harness.o"], directory / "harness")
    return Build(keys, schema, directory, objects, Harness(directory / "harness"), error_codes(directory))
