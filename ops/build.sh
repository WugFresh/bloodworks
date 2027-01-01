#!/usr/bin/env bash
# 1-command source build: install pinned Blood toolchain, fetch packages,
# compile thin-LTO release binary, and run offline smoke checks.
# Usage: bash ops/build.sh [app]
set -euo pipefail

cd "$(dirname "$0")/.."
app="${1:-bsf}"
[[ $app =~ ^[a-z][a-z0-9_]*$ ]] || { echo "Invalid app name: $app" >&2; exit 2; }
[[ -f "apps/$app/VERSION" ]] || { echo "Unknown app: $app" >&2; exit 2; }
version="$(tr -d '\r\n' < "apps/$app/VERSION")"

bin="$(sh ops/toolchain/install-blood.sh)"
export PATH="$bin:$PATH"

if [[ "$(uname -sm)" == "Linux x86_64" && -z "${BLOOD_CPU:-}" ]]; then
    export BLOOD_CPU=x86-64
fi

blood --version
blood pkg fetch
blood build "$app.main" --release --lto=thin -o "./$app"

smoke="$(mktemp -d)"
trap 'rm -rf "$smoke"' EXIT
export BSF_HOME="$smoke/home"

"./$app" --version | grep -F -- "$version"
"./$app" --help > "$smoke/help"
test -s "$smoke/help"
if [[ $app == bsf ]]; then
    "./$app" doctor --json | python3 -c 'import json, sys; assert isinstance(json.load(sys.stdin), dict)'
fi
