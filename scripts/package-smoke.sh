#!/usr/bin/env bash
# Smoke test of an installed ailuropoda package (run by the Package CI job).
#
# Uses only what `pip install ailuropoda` provides: the `ailuropoda` and
# `protoc-gen-ailuropoda` entry points, the packaged ailuropoda.proto, and
# the protoc bundled with grpcio-tools. Generates code through both entry
# points, checks they agree, and compiles the result against the system
# TinyCBOR with warnings as errors.
set -euo pipefail

protos=$(cd "$(dirname "$0")/../tests/protos" && pwd)
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
cd "$out" # not the checkout: `import ailuropoda` must find the installed package

ailuropoda --version
proto_path=$(ailuropoda --print-proto-path)
test -f "$proto_path/ailuropoda.proto"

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

read -r -a tinycbor_cflags <<<"$(pkg-config --cflags tinycbor)"
find cli plugin -name '*.c' -print0 | while IFS= read -r -d '' source; do
    gcc -std=c99 -Wall -Wextra -Werror -I"$(dirname "$source" | cut -d/ -f1)" "${tinycbor_cflags[@]}" \
        -c "$source" -o /dev/null
done
echo "package smoke test passed"
