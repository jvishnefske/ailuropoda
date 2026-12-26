#!/usr/bin/env bash
# Smoke test of an installed ailuropoda package (run by the Package CI job).
#
# Uses only what `pip install ailuropoda` provides: the `ailuropoda` and
# `protoc-gen-ailuropoda` entry points, the packaged ailuropoda.proto, and
# the protoc bundled with grpcio-tools. Generates code through both entry
# points and checks they agree. Compiling and running the generated C is the
# job of the test suite (make test), not of this script.
set -euo pipefail

protos=$(cd "$(dirname "$0")/../tests/protos" && pwd)
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
cd "$out" # not the checkout: `import ailuropoda` must find the installed package

ailuropoda --version
proto_path=$(ailuropoda --print-proto-path)
[[ -f "$proto_path/ailuropoda.proto" ]]

ailuropoda "$protos/kitchen.proto" "$protos/legacy.proto" "$protos/editions.proto" --output-dir cli

grpc_include=$(python -c 'import grpc_tools, pathlib; print(pathlib.Path(grpc_tools.__file__).parent / "_proto")')
mkdir plugin
python -m grpc_tools.protoc -I"$protos" -I"$proto_path" -I"$grpc_include" \
    --ailuropoda_out=plugin --ailuropoda_opt=default_max_length=16,default_max_size=16 \
    kitchen.proto common.proto legacy.proto editions.proto \
    google/protobuf/timestamp.proto google/protobuf/duration.proto google/protobuf/wrappers.proto

for name in kitchen common legacy editions google/protobuf/timestamp; do
    cmp "cli/$name.cbor.h" "plugin/$name.cbor.h"
    cmp "cli/$name.cbor.c" "plugin/$name.cbor.c"
done

# The runtime sources are package data too.
[[ -s cli/ailuropoda_cbor.c ]]
[[ -s cli/ailuropoda_cbor.h ]]
[[ -s cli/CMakeLists.txt ]]
echo "package smoke test passed"
