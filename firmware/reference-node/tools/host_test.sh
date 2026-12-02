#!/usr/bin/env bash
# Tests del núcleo del firmware en el host + validación contra el contrato v1.
# Uso: firmware/reference-node/tools/host_test.sh   (requiere g++, python3, jsonschema)
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
root="$(cd "$here/../.." && pwd)"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
g++ -std=c++17 -Wall -Wextra -Werror -I "$here/lib/contract/src" \
  "$here"/lib/contract/src/*.cpp "$here/test/host/test_contract.cpp" -o "$out/test_contract"
mkdir -p "$out/msgs"
"$out/test_contract" "$out/msgs"
python3 "$here/tools/validate_messages.py" "$out/msgs" "$root"
