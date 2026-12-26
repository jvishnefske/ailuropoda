"""Build the libFuzzer targets for the generated TinyCBOR decoders.

Same steps as tests/cbuild.py: generate code for every test schema, compile
it with warnings as errors, and link a harness. Here the compiler is clang
with -fsanitize=fuzzer,address,undefined, and TinyCBOR itself is compiled
from source into each target so that the fuzzer sees its branches and the
sanitizers its memory accesses.

    python fuzz/targets.py --tinycbor PATH/TO/tinycbor [--out fuzz/build]

writes fuzz/build/fuzz_decode_<keys> for each key mode, and with --seeds
regenerates fuzz/corpus/decode_<keys>/ from tests/samples.py.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY_MODES = ("number", "name")
SANITIZE = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer", "-g", "-O1"]
TINYCBOR_SOURCES = [
    "cborparser.c",
    "cborparser_dup_string.c",
    "cborparser_float.c",
    "cborencoder.c",
    "cborencoder_close_container_checked.c",
    "cborencoder_float.c",
    "cborerrorstrings.c",
    "cborvalidation.c",
]
HARNESS = Path(__file__).with_name("harness.c.in")


def use_test_modules() -> None:
    """Import the package and the test helpers the way pytest does
    (pyproject's pythonpath = ["src", "tests"])."""
    for path in (ROOT / "tests", ROOT / "src"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))


def schema():
    use_test_modules()
    from ailuropoda.frontend import load_proto_files
    from support import PROTOS, SCHEMA_FILES

    return load_proto_files([PROTOS / name for name in SCHEMA_FILES], [PROTOS])


def message_types(loaded) -> list[str]:
    """C type names in the order the harness's selector byte indexes them."""
    return sorted(m.c_name for m in loaded.messages.values())


def build(keys: str, tinycbor: Path, out: Path, cc: str) -> Path:
    loaded = schema()
    from ailuropoda.cgen import generate
    from ailuropoda.cli import write_outputs
    from cbuild import WARNINGS, run

    directory = out / keys
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    outputs = generate(loaded, keys)
    write_outputs(outputs, directory)
    instrument = ["-fsanitize=fuzzer-no-link", *SANITIZE]
    # TinyCBOR's header is third-party: -isystem, as an installed one would be
    # (clang's -Wconversion flags an inline function in it that gcc does not).
    include = ["-isystem", str(tinycbor / "src"), f"-I{directory}"]

    objects = []
    for name in TINYCBOR_SOURCES:
        target = directory / f"tinycbor_{name}.o"
        run([cc, "-std=c99", *instrument, *include, "-c", tinycbor / "src" / name, "-o", target])
        objects.append(target)
    for name in sorted(outputs):
        if name.endswith(".c"):
            target = directory / (name.replace("/", "_") + ".o")
            run([cc, "-std=c99", *WARNINGS, *instrument, *include, "-c", directory / name, "-o", target])
            objects.append(target)

    types = message_types(loaded)
    source = HARNESS.read_text() % {
        "includes": "\n".join(f'#include "{n}"' for n in sorted(outputs) if n.endswith(".cbor.h")),
        "codecs": "\n".join(f"CODEC({t})" for t in types),
        "table": "\n".join(f'    {{"{t}", sizeof({t}), dec_{t}, enc_{t}}},' for t in types),
    }
    harness = directory / "harness.c"
    harness.write_text(source)
    run([cc, "-std=c99", *WARNINGS, *instrument, *include, "-c", harness, "-o", directory / "harness.o"])
    executable = out / f"fuzz_decode_{keys}"
    run([cc, "-fsanitize=fuzzer", *SANITIZE, *objects, directory / "harness.o", "-o", executable])
    return executable


def write_seeds(keys: str) -> int:
    """One seed per sample value: selector byte + its canonical encoding."""
    loaded = schema()
    from model import Model
    from samples import SAMPLES

    model = Model(loaded, keys)
    types = message_types(loaded)
    corpus = ROOT / "fuzz" / "corpus" / f"decode_{keys}"
    shutil.rmtree(corpus, ignore_errors=True)
    corpus.mkdir(parents=True)
    count = 0
    for name, values in sorted(SAMPLES.items()):
        selector = bytes([types.index(loaded.messages[name].c_name)])
        for value in values:
            data = selector + model.canonical(name, value)
            (corpus / hashlib.sha256(data).hexdigest()).write_bytes(data)
            count += 1
    return count


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tinycbor", type=Path, required=True, help="TinyCBOR source tree")
    parser.add_argument("--out", type=Path, default=ROOT / "fuzz" / "build")
    parser.add_argument("--cc", default="clang")
    parser.add_argument("--keys", choices=KEY_MODES, action="append", help="default: every key mode")
    parser.add_argument("--seeds", action="store_true", help="regenerate fuzz/corpus from tests/samples.py")
    args = parser.parse_args(argv)
    for keys in args.keys or KEY_MODES:
        if args.seeds:
            print(f"decode_{keys}: {write_seeds(keys)} seeds")
        print(build(keys, args.tinycbor.resolve(), args.out.resolve(), args.cc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
