#!/usr/bin/env bash
# Usage: bash ops/release/build-unix.sh bsf linux-x64
set -euo pipefail
cd "$(dirname "$0")/../.."
app=${1:?app required}
target=${2:-}
if [[ -z $target ]]; then
    case "$(uname -sm)" in
        "Linux x86_64") target=linux-x64 ;;
        "Linux aarch64"|"Linux arm64") target=linux-arm64 ;;
        "Darwin arm64") target=macos-arm64 ;;
        *) echo "Specify a supported release target" >&2; exit 2 ;;
    esac
fi
[[ $app =~ ^[a-z][a-z0-9_]*$ ]] || exit 2
version=$(jq -er --arg app "$app" --arg target "$target" \
    '.apps[] | select(.name == $app and (.targets | index($target))) | .version' \
    ops/release/apps.json)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && $version == "$(tr -d '\r\n' < "apps/$app/VERSION")" ]]

build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
export BSF_HOME="$build/home" BLOOD_OBJ_CACHE=0
exe="$build/$app"
# Build on the target host: Blood's FFI checks reject cross-sysroot headers.
case "$(uname -sm):$target" in
    "Linux x86_64:linux-x64") export BLOOD_CPU=x86-64-v3 ;;
    "Linux x86_64:linux-x64-baseline") export BLOOD_CPU=x86-64 ;;
    "Linux aarch64:linux-arm64"|"Linux arm64:linux-arm64") export BLOOD_CPU=generic ;;
    "Darwin arm64:macos-arm64") export BLOOD_CPU=generic ;;
    *) echo "Unsupported host/target pair: $(uname -sm):$target" >&2; exit 2 ;;
esac

blood build --release --opt s --lto=thin "$app.main" -o "$exe"
if [[ $target == macos-* ]]; then
    strip -x "$exe" && codesign -s - --force "$exe"
fi
"$exe" --version | grep -F -- "$version"
"$exe" --help > "$build/help"
test -s "$build/help"
if [[ $app == bsf ]]; then
    "$exe" doctor --json | jq -e 'type == "object"' > /dev/null
fi

mkdir -p dist
tar -czf "dist/$app-$version-$target.tar.gz" LICENSE NOTICE THIRD_PARTY_NOTICES.md \
    -C "$build" "$app"
