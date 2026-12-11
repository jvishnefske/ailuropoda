"""protoc plugin mode, in process and through a real protoc run."""

from __future__ import annotations

import io
import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from google.protobuf import descriptor_pb2
from google.protobuf.compiler import plugin_pb2

from ailuropoda.cgen import generate
from ailuropoda.frontend import PROTO_DIR, Defaults, compile_protos, load_schema
from ailuropoda.plugin import main, parse_parameters, process
from ailuropoda.schema import SchemaError
from support import PROTOS

SRC = Path(__file__).parent.parent / "src"


def request_for(files: list[str], parameter: str = "", to_generate: list[str] | None = None):
    descriptor_set, names = compile_protos([PROTOS / f for f in files], [PROTOS])
    file_set = descriptor_pb2.FileDescriptorSet.FromString(descriptor_set)
    return plugin_pb2.CodeGeneratorRequest(
        file_to_generate=to_generate or names, parameter=parameter, proto_file=file_set.file
    )


def test_parse_parameters():
    assert parse_parameters("") == ("number", Defaults(), False)
    assert parse_parameters("keys=name, default_max_length=8,default_max_size=4,default_max_count=2,cmake") == (
        "name",
        Defaults(8, 4, 2),
        True,
    )
    assert parse_parameters("cmake=true")[2] is True
    for bad in ("bogus", "default_max_length=abc", "cmake=maybe", "default_max_count"):
        with pytest.raises(SchemaError, match="unknown or malformed plugin parameter"):
            parse_parameters(bad)


def test_process_generates_only_the_requested_files():
    response = process(request_for(["kitchen.proto"]))
    assert response.error == ""
    assert sorted(f.name for f in response.file) == [
        "ailuropoda_cbor.c",
        "ailuropoda_cbor.h",
        "kitchen.cbor.c",
        "kitchen.cbor.h",
    ]
    features = plugin_pb2.CodeGeneratorResponse
    assert response.supported_features & features.FEATURE_PROTO3_OPTIONAL
    assert response.supported_features & features.FEATURE_SUPPORTS_EDITIONS
    assert response.minimum_edition == descriptor_pb2.EDITION_PROTO2
    assert response.maximum_edition >= descriptor_pb2.EDITION_2023


def test_process_output_matches_the_library_api():
    request = request_for(["kitchen.proto"], "keys=name,cmake")
    descriptor_set = descriptor_pb2.FileDescriptorSet(file=request.proto_file).SerializeToString()
    expected = generate(load_schema(descriptor_set, ["kitchen.proto"]), "name", cmake=True)
    assert {f.name: f.content for f in process(request).file} == expected


def test_process_reports_schema_errors_in_the_response(tmp_path):
    (tmp_path / "r.proto").write_text('syntax = "proto3"; message Node { Node next = 1; }')
    descriptor_set, _ = compile_protos([tmp_path / "r.proto"], [tmp_path])
    file_set = descriptor_pb2.FileDescriptorSet.FromString(descriptor_set)
    request = plugin_pb2.CodeGeneratorRequest(file_to_generate=["r.proto"], proto_file=file_set.file)
    response = process(request)
    assert "recursive message type: Node -> Node" in response.error
    assert len(response.file) == 0
    assert "unknown key mode" in process(request_for(["common.proto"], "keys=yaml")).error
    assert "malformed plugin parameter" in process(request_for(["common.proto"], "nonsense")).error


def test_main_reads_a_request_and_writes_a_response():
    stdin = io.BytesIO(request_for(["common.proto"]).SerializeToString())
    stdout = io.BytesIO()
    assert main(stdin, stdout) == 0
    response = plugin_pb2.CodeGeneratorResponse.FromString(stdout.getvalue())
    assert "common.cbor.h" in [f.name for f in response.file]


def test_plugin_module_runs_as_a_script(monkeypatch):
    """What the protoc-gen-ailuropoda executable does: stdin -> stdout."""
    request = request_for(["common.proto"]).SerializeToString()
    stdout = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(request)))
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(stdout))
    monkeypatch.delitem(sys.modules, "ailuropoda.plugin")
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("ailuropoda.plugin", run_name="__main__")
    assert exit_info.value.code == 0
    response = plugin_pb2.CodeGeneratorResponse.FromString(stdout.getvalue())
    assert "common.cbor.c" in [f.name for f in response.file]


# -- through protoc -------------------------------------------------------------


@pytest.fixture
def plugin_executable(tmp_path):
    """A protoc-gen-ailuropoda executable that runs this checkout's plugin module."""
    script = tmp_path / "bin" / "protoc-gen-ailuropoda"
    script.parent.mkdir()
    script.write_text(f'#!/bin/sh\nPYTHONPATH="{SRC}" exec "{sys.executable}" -m ailuropoda.plugin\n')
    script.chmod(0o755)
    return script


PROTOC_COMMANDS = {"protoc": ["protoc"], "grpcio-tools": [sys.executable, "-m", "grpc_tools.protoc"]}


def run_protoc(compiler: str, plugin: Path, out: Path, *arguments: str) -> subprocess.CompletedProcess:
    out.mkdir(exist_ok=True)
    includes = [f"-I{PROTOS}", f"-I{PROTO_DIR}"]
    if compiler == "grpcio-tools":
        import grpc_tools

        includes.append(f"-I{Path(grpc_tools.__file__).parent / '_proto'}")
    command = [
        *PROTOC_COMMANDS[compiler],
        f"--plugin=protoc-gen-ailuropoda={plugin}",
        *includes,
        f"--ailuropoda_out={out}",
        *arguments,
    ]
    return subprocess.run(command, capture_output=True, text=True, env=dict(os.environ))


@pytest.mark.parametrize("compiler", ["protoc", "grpcio-tools"])
def test_protoc_runs_the_plugin(compiler, plugin_executable, tmp_path):
    out = tmp_path / "out"
    files = ["kitchen.proto", "common.proto", "google/protobuf/timestamp.proto"]
    result = run_protoc(compiler, plugin_executable, out, "--ailuropoda_opt=keys=name,cmake", *files)
    assert result.returncode == 0, result.stderr
    written = {p.relative_to(out).as_posix(): p.read_text() for p in out.rglob("*") if p.is_file()}

    descriptor_set, _ = compile_protos([PROTOS / "kitchen.proto"], [PROTOS])
    expected = generate(load_schema(descriptor_set, files), "name", cmake=True)
    assert written == expected
    assert "google/protobuf/timestamp.cbor.h" in written and "google/protobuf/duration.cbor.h" not in written


@pytest.mark.parametrize("compiler", ["protoc", "grpcio-tools"])
def test_protoc_runs_the_plugin_on_proto2_and_editions(compiler, plugin_executable, tmp_path):
    result = run_protoc(compiler, plugin_executable, tmp_path / "out", "legacy.proto", "editions.proto")
    assert result.returncode == 0, result.stderr
    assert "ed_Closed_CLOSED_ONE = 1" in (tmp_path / "out" / "editions.cbor.h").read_text()
    assert "legacy_v1_Record" in (tmp_path / "out" / "legacy.cbor.h").read_text()


def test_protoc_reports_plugin_errors(plugin_executable, tmp_path):
    (tmp_path / "u.proto").write_text('syntax = "proto3"; message U { string s = 1; }')
    command = [
        "protoc",
        f"--plugin=protoc-gen-ailuropoda={plugin_executable}",
        f"-I{tmp_path}",
        f"--ailuropoda_out={tmp_path}",
        "u.proto",
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode != 0
    assert "U.s: string has no bound" in result.stderr
    assert not (tmp_path / "u.cbor.h").exists()
    result = subprocess.run(
        [*command[:-1], "--ailuropoda_opt=default_max_length=9", "u.proto"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "char s[10];" in (tmp_path / "u.cbor.h").read_text()
