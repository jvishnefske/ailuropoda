"""Command line interface."""

from __future__ import annotations

import os
import runpy
import subprocess
import sys

import pytest

from ailuropoda import __version__
from ailuropoda.cli import main, write_outputs
from ailuropoda.frontend import PROTO_DIR, compile_protos
from ailuropoda.schema import SchemaError
from support import PROTOS


def test_generates_files_for_the_schema_and_its_imports(tmp_path, capsys):
    out = tmp_path / "out"
    assert main([str(PROTOS / "kitchen.proto"), "-I", str(PROTOS), "--output-dir", str(out)]) == 0
    names = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert names == [
        "CMakeLists.txt",
        "ailuropoda_cbor.c",
        "ailuropoda_cbor.h",
        "common.cbor.c",
        "common.cbor.h",
        "google/protobuf/duration.cbor.c",
        "google/protobuf/duration.cbor.h",
        "google/protobuf/timestamp.cbor.c",
        "google/protobuf/timestamp.cbor.h",
        "google/protobuf/wrappers.cbor.c",
        "google/protobuf/wrappers.cbor.h",
        "kitchen.cbor.c",
        "kitchen.cbor.h",
    ]
    assert f"wrote 13 files to {out}" in capsys.readouterr().err


def test_include_dir_defaults_to_the_directory_of_the_input(tmp_path):
    assert main([str(PROTOS / "kitchen.proto"), "-o", str(tmp_path)]) == 0
    assert (tmp_path / "kitchen.cbor.h").is_file()


def test_keys_and_no_cmake_options(tmp_path):
    assert main([str(PROTOS / "common.proto"), "-o", str(tmp_path), "--keys", "name", "--no-cmake"]) == 0
    assert 'cbor_encode_text_string(&map, "x", 1);' in (tmp_path / "common.cbor.c").read_text()
    assert not (tmp_path / "CMakeLists.txt").exists()


def test_default_capacity_options(tmp_path):
    (tmp_path / "d.proto").write_text(
        'syntax = "proto3"; message D { string s = 1; bytes b = 2; repeated int32 r = 3; }'
    )
    arguments = [str(tmp_path / "d.proto"), "-o", str(tmp_path / "out")]
    assert main(arguments) == 1
    defaults = ["--default-max-length", "7", "--default-max-size", "5", "--default-max-count", "3"]
    assert main([*arguments, *defaults]) == 0
    header = (tmp_path / "out" / "d.cbor.h").read_text()
    assert "char s[8];" in header and "uint8_t bytes[5]; } b;" in header and "int32_t r[3];" in header


def test_schema_errors_exit_with_status_1_and_a_message(tmp_path, capsys):
    (tmp_path / "r.proto").write_text('syntax = "proto3"; message Node { Node next = 1; }')
    assert main([str(tmp_path / "r.proto"), "-o", str(tmp_path / "out")]) == 1
    assert "ailuropoda: error: recursive message type: Node -> Node" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_missing_input_file(tmp_path, capsys):
    assert main([str(tmp_path / "nope.proto")]) == 1
    assert "ailuropoda: error: proto file not found" in capsys.readouterr().err


def test_no_input_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2
    assert "no input" in capsys.readouterr().err


def test_explicit_protoc_that_does_not_exist(tmp_path, capsys):
    assert main([str(PROTOS / "common.proto"), "-o", str(tmp_path), "--protoc", "/no/such/protoc"]) == 1
    assert "protoc not found: /no/such/protoc" in capsys.readouterr().err


def test_descriptor_set_input(tmp_path, capsys):
    descriptor_set, _ = compile_protos([PROTOS / "kitchen.proto"], [PROTOS])
    path = tmp_path / "schema.binpb"
    path.write_bytes(descriptor_set)
    # without names: the files nothing else imports (kitchen.proto), plus their imports
    assert main(["--descriptor-set", str(path), "-o", str(tmp_path / "all")]) == 0
    assert (tmp_path / "all" / "kitchen.cbor.h").is_file() and (tmp_path / "all" / "common.cbor.h").is_file()
    # only the named file
    assert main(["--descriptor-set", str(path), "common.proto", "-o", str(tmp_path / "one")]) == 0
    assert (tmp_path / "one" / "common.cbor.h").is_file() and not (tmp_path / "one" / "kitchen.cbor.h").exists()
    assert main(["--descriptor-set", str(tmp_path / "missing.binpb")]) == 1
    assert "descriptor set not found" in capsys.readouterr().err


def test_descriptor_set_path_validation(tmp_path, monkeypatch, capsys):
    descriptor_set, _ = compile_protos([PROTOS / "common.proto"], [PROTOS])
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside.binpb"
    outside.write_bytes(descriptor_set)
    inside = work / "schema.binpb"
    inside.write_bytes(descriptor_set)
    escape_link = work / "link.binpb"
    escape_link.symlink_to(outside)

    monkeypatch.chdir(work)
    # relative path within cwd is accepted
    assert main(["--descriptor-set", "schema.binpb", "-o", "out"]) == 0
    assert (work / "out" / "common.cbor.h").is_file()

    # explicit parent traversal is rejected
    assert main(["--descriptor-set", "../outside.binpb", "-o", "out2"]) == 1
    assert "must not contain '..'" in capsys.readouterr().err

    # symlink escaping the allowed base directory is rejected
    assert main(["--descriptor-set", "link.binpb", "-o", "out3"]) == 1
    assert "escapes allowed directory" in capsys.readouterr().err


def test_write_outputs_rejects_path_traversal(tmp_path):
    out = tmp_path / "out"
    with pytest.raises(SchemaError, match="output path escapes output directory"):
        write_outputs({"../escape.h": "bad"}, out)
    assert not (tmp_path / "escape.h").exists()


def test_print_proto_path_names_the_directory_with_the_options_file(capsys):
    assert main(["--print-proto-path"]) == 0
    printed = capsys.readouterr().out.strip()
    assert printed == str(PROTO_DIR)
    assert (PROTO_DIR / "ailuropoda.proto").is_file()


def test_python_m_ailuropoda_runs_the_cli(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["ailuropoda", "--print-proto-path"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("ailuropoda", run_name="__main__")
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == str(PROTO_DIR)


def test_module_entry_point_and_version():
    environment = dict(os.environ, PYTHONPATH=str(PROTOS.parent.parent / "src"))
    command = [sys.executable, "-m", "ailuropoda", "--version"]
    result = subprocess.run(command, capture_output=True, text=True, env=environment)
    assert result.returncode == 0
    assert result.stdout.strip() == f"ailuropoda {__version__}"
