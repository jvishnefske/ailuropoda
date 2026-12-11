"""Compile and run hand-written C against the generated API; build with CMake; C++ headers."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from ailuropoda.cli import main
from cbuild import SANITIZE, WARNINGS, compile_c, link, run, tinycbor_flags

HERE = Path(__file__).parent


def test_c_program_using_the_generated_api(number_build):
    directory = number_build.directory
    compile_c(HERE / "c" / "test_api.c", directory / "test_api.o", directory)
    link([*number_build.objects, directory / "test_api.o"], directory / "test_api")
    result = subprocess.run([directory / "test_api"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "all checks passed\n"


def test_generated_headers_compile_as_cpp(number_build):
    directory = number_build.directory
    headers = sorted(path.relative_to(directory).as_posix() for path in directory.rglob("*.cbor.h"))
    assert "google/protobuf/timestamp.cbor.h" in headers
    source = directory / "headers.cpp"
    body = "int main() { demo_Scalars s; init_demo_Scalars(&s); return s.f_int32; }\n"
    source.write_text("".join(f'#include "{h}"\n' for h in headers) + body)
    flags = ["-std=c++17", "-Wall", "-Wextra", "-Werror", "-Wpedantic", *SANITIZE]
    run(["g++", *flags, f"-I{directory}", *tinycbor_flags("--cflags"), "-c", source, "-o", directory / "headers.o"])
    link([*number_build.objects, directory / "headers.o"], directory / "headers")
    run([directory / "headers"])


def test_generated_code_compiles_without_sanitizers_at_o2(number_build, tmp_path):
    """Optimised builds enable more diagnostics (e.g. maybe-uninitialized)."""
    directory = number_build.directory
    for source in sorted(directory.rglob("*.c")):
        if source.name in ("harness.c", "errors.c"):
            continue
        flags = ["-std=c99", "-O2", *WARNINGS, f"-I{directory}", *tinycbor_flags("--cflags")]
        run(["gcc", *flags, "-c", source, "-o", tmp_path / "out.o"])


def test_generated_cmake_project_builds_and_runs(tmp_path):
    """The CMakeLists.txt written next to the sources builds a usable library."""
    generated = tmp_path / "generated_cbor"
    protos = HERE.parent / "protos"
    assert main([str(protos / "kitchen.proto"), "-I", str(protos), "-o", str(generated)]) == 0
    (tmp_path / "main.c").write_text(
        r"""
#include <stdio.h>
#include "kitchen.cbor.h"

int main(void)
{
    uint8_t buffer[64];
    size_t i, size;
    CborEncoder encoder;
    common_Point point;
    init_common_Point(&point);
    point.x = 1;
    point.y = -2;
    cbor_encoder_init(&encoder, buffer, sizeof(buffer), 0);
    if (encode_common_Point(&point, &encoder) != CborNoError) {
        return 1;
    }
    size = cbor_encoder_get_buffer_size(&encoder, buffer);
    for (i = 0; i < size; ++i) {
        printf("%02x", buffer[i]);
    }
    return 0;
}
"""
    )
    (tmp_path / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.15)\n"
        "project(consumer C)\n"
        "add_compile_options(-Wall -Wextra -Werror)\n"
        "add_subdirectory(generated_cbor)\n"
        "add_executable(consumer main.c)\n"
        "target_link_libraries(consumer PRIVATE cbor_generated)\n"
    )
    build = tmp_path / "build"
    environment = dict(os.environ, CMAKE_BUILD_PARALLEL_LEVEL="4")
    run(["cmake", "-S", tmp_path, "-B", build, "-DCMAKE_BUILD_TYPE=Release"], env=environment)
    run(["cmake", "--build", build], env=environment)
    assert run([build / "consumer"]).stdout == "a201010221"
