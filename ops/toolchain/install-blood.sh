#!/bin/sh
# Prints the directory to prepend to PATH. Cache archives, never trust a cached binary.
set -eu
umask 077
case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) target=linux-x86_64 ;;
    Linux-aarch64|Linux-arm64) target=linux-arm64 ;;
    Darwin-arm64) target=macos-arm64 ;;
    *) echo "Unsupported Blood host: $(uname -sm)" >&2; exit 1 ;;
esac

lock=$(dirname "$0")/toolchain.lock.json
pin=$(python3 - "$lock" "$target" <<'PY'
import json, re, sys
with open(sys.argv[1]) as f:
    data = json.load(f)
version, artifact = data["version"], data["artifacts"][sys.argv[2]]
url = f"https://github.com/anomalyco/blood/releases/download/v{version}/blood-{version}-{sys.argv[2]}.tar.gz"
if (not re.fullmatch(r"\d+\.\d+\.\d+", version) or artifact["url"] != url
        or not re.fullmatch("[a-f0-9]{64}", artifact["sha256"])):
    sys.exit("Invalid Blood pin")
print(version, url, artifact["sha256"])
PY
)
read -r version url expected <<EOF
$pin
EOF

root=${BLOOD_INSTALL_ROOT:-"$HOME/.bloodlang"}
mkdir -p "$root/cache"
root=$(cd "$root" && pwd -P)
archive=$root/cache/${url##*/}
dest=$root/$version-$target
tmp=$(mktemp -d "$root/.install.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' INT TERM HUP

verify() {
    if command -v sha256sum >/dev/null; then
        digest=$(sha256sum < "$1") || return 1
    else
        digest=$(shasum -a 256 < "$1") || return 1
    fi
    [ "${digest%% *}" = "$expected" ]
}
if [ ! -f "$archive" ] || ! verify "$archive"; then
    curl --proto '=https' -fsSL --retry 3 -o "$tmp/download" "$url"
    verify "$tmp/download" || { echo "Blood SHA-256 mismatch" >&2; exit 1; }
    mv -f "$tmp/download" "$archive"
fi

mkdir "$tmp/dist"
tar -xzf "$archive" -C "$tmp/dist"
test -x "$tmp/dist/blood"
if [ -e "$dest" ]; then mv "$dest" "$tmp/previous"; fi
mv "$tmp/dist" "$dest"
if [ -n "${GITHUB_PATH:-}" ]; then printf '%s\n' "$dest" >> "$GITHUB_PATH"; fi
printf '%s\n' "$dest"
