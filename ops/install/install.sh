#!/bin/sh
# Install or upgrade Bloodforce (bsf) on macOS (arm64) and Linux (x64/arm64).
# Usage: curl -fsSL https://raw.githubusercontent.com/WugFresh/bloodworks/main/ops/install/install.sh | sh
set -eu
umask 077

repo="${BSF_REPO:-WugFresh/bloodworks}"
case "$repo" in
    *[!A-Za-z0-9_./-]* | "" | */*/* | [!A-Za-z0-9]* )
        echo "error: invalid BSF_REPO '$repo'" >&2
        exit 1
        ;;
    */*) ;;
    *)
        echo "error: invalid BSF_REPO '$repo'" >&2
        exit 1
        ;;
esac

api_url="${BSF_API_URL:-https://api.github.com/repos/$repo/releases?per_page=30}"
release_base="${BSF_RELEASE_BASE_URL:-https://github.com/$repo/releases/download}"
release_base="${release_base%/}"

if [ -n "${BSF_TARGET:-}" ]; then
    target="$BSF_TARGET"
else
    case "$(uname -s)-$(uname -m)" in
        Linux-x86_64|Linux-amd64)
            if [ -r /proc/cpuinfo ] && grep -qi '^flags' /proc/cpuinfo && ! grep -qiw 'avx2' /proc/cpuinfo; then
                target="linux-x64-baseline"
            else
                target="linux-x64"
            fi
            ;;
        Linux-aarch64|Linux-arm64)   target="linux-arm64" ;;
        Darwin-arm64|Darwin-aarch64) target="macos-arm64" ;;
        *)
            echo "error: unsupported platform $(uname -s)-$(uname -m)" >&2
            exit 1
            ;;
    esac
fi

case "$target" in
    linux-x64|linux-x64-baseline|linux-arm64|macos-arm64) ;;
    *)
        echo "error: unsupported BSF_TARGET '$target'" >&2
        exit 1
        ;;
esac

if [ -n "${BSF_INSTALL_DIR:-}" ]; then
    bin_dir="$BSF_INSTALL_DIR"
else
    if [ -z "${HOME:-}" ]; then
        echo "error: HOME is not set; specify BSF_INSTALL_DIR" >&2
        exit 1
    fi
    bin_dir="$HOME/.local/bin"
fi
mkdir -p "$bin_dir"
bin_dir="$(cd "$bin_dir" && pwd -P)"

resolve_latest_ver() {
    if [ -z "${BSF_API_URL:-}" ]; then
        eff="$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/$repo/releases/latest" 2>/dev/null || true)"
        cand="${eff##*/}"
        case "$cand" in
            bsf-v[0-9]*.[0-9]*.[0-9]*)
                v="${cand#bsf-v}"
                if printf '%s\n' "$v" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'; then
                    printf '%s\n' "$v"
                    return 0
                fi
                ;;
        esac
    fi
    json="$(curl -fsSL -H 'Accept: application/vnd.github+json' -H 'User-Agent: bloodforce-installer' "$api_url")"
    best="$(printf '%s\n' "$json" | awk '
        BEGIN { depth=0; in_str=0; esc=0; obj=""; best=""; bm=-1; bn=-1; bp=-1 }
        {
            len = length($0)
            for (i = 1; i <= len; i++) {
                c = substr($0, i, 1)
                if (in_str) {
                    if (depth == 1) obj = obj c
                    if (esc) { esc = 0 }
                    else if (c == "\\") { esc = 1 }
                    else if (c == "\"") { in_str = 0 }
                    continue
                }
                if (c == "\"") {
                    in_str = 1
                    if (depth == 1) obj = obj c
                } else if (c == "{") {
                    depth++
                    if (depth == 1) obj = "{"
                } else if (c == "}") {
                    if (depth == 1) {
                        obj = obj "}"
                        if (obj !~ /"draft"[[:space:]]*:[[:space:]]*true/ && obj !~ /"prerelease"[[:space:]]*:[[:space:]]*true/) {
                            if (match(obj, /"tag_name"[[:space:]]*:[[:space:]]*"bsf-v[0-9]+\.[0-9]+\.[0-9]+"/)) {
                                tok = substr(obj, RSTART, RLENGTH)
                                sub(/^.*"bsf-v/, "", tok)
                                sub(/"$/, "", tok)
                                n = split(tok, p, ".")
                                if (n == 3) {
                                    maj = p[1] + 0; min = p[2] + 0; pat = p[3] + 0
                                    if (maj > bm || (maj == bm && min > bn) || (maj == bm && min == bn && pat > bp)) {
                                        bm = maj; bn = min; bp = pat; best = tok
                                    }
                                }
                            }
                        }
                        obj = ""
                    }
                    if (depth > 0) depth--
                } else if (depth == 1) {
                    obj = obj c
                }
            }
        }
        END { if (best != "") print best }
    ')"
    if [ -z "$best" ]; then
        echo "error: unable to locate a non-prerelease bsf-v* tag from $api_url" >&2
        exit 1
    fi
    printf '%s\n' "$best"
}

if [ -n "${BSF_VERSION:-}" ]; then
    ver="${BSF_VERSION#bsf-v}"
    ver="${ver#v}"
    if ! printf '%s\n' "$ver" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'; then
        echo "error: invalid BSF_VERSION '$BSF_VERSION' (expected X.Y.Z)" >&2
        exit 1
    fi
else
    ver="$(resolve_latest_ver)"
fi

tag="bsf-v${ver}"
archive="bsf-${ver}-${target}.tar.gz"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/bsf-install.XXXXXX")"
cleanup() { rm -rf "$tmp"; }
trap cleanup EXIT
trap 'cleanup; exit 1' INT TERM HUP

curl -fsSL --retry 3 -o "$tmp/$archive" "$release_base/$tag/$archive"
curl -fsSL --retry 3 -o "$tmp/SHA256SUMS.txt" "$release_base/$tag/SHA256SUMS.txt"

expected="$(awk -v f="$archive" '$0 ~ ("^[0-9a-f]{64}  " f "$") { print substr($0, 1, 64) }' "$tmp/SHA256SUMS.txt")"
if [ -z "$expected" ] || [ "${#expected}" -ne 64 ]; then
    echo "error: missing checksum entry for $archive in SHA256SUMS.txt" >&2
    exit 1
fi

if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum < "$tmp/$archive" | awk '{print tolower($1)}')"
elif command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 < "$tmp/$archive" | awk '{print tolower($1)}')"
elif command -v openssl >/dev/null 2>&1; then
    actual="$(openssl dgst -sha256 < "$tmp/$archive" | awk '{print tolower($NF)}')"
else
    echo "error: need sha256sum, shasum, or openssl to verify SHA-256" >&2
    exit 1
fi

if [ "$actual" != "$expected" ]; then
    echo "error: SHA-256 mismatch for $archive (expected $expected, got $actual)" >&2
    exit 1
fi

mkdir -p "$tmp/unpack"
tar -xzf "$tmp/$archive" -C "$tmp/unpack" bsf
for notice in LICENSE NOTICE THIRD_PARTY_NOTICES.md; do
    if tar -tzf "$tmp/$archive" "$notice" >/dev/null 2>&1; then
        tar -xzf "$tmp/$archive" -C "$tmp/unpack" "$notice"
        cp -f "$tmp/unpack/$notice" "$bin_dir/$notice"
    fi
done

staged="$bin_dir/.bsf.new.$$"
cp -f "$tmp/unpack/bsf" "$staged"
chmod 0755 "$staged"
mv -f "$staged" "$bin_dir/bsf"

dedup_path="$bin_dir"
old_ifs="$IFS"
IFS=":"
for entry in ${PATH:-}; do
    [ -z "$entry" ] && continue
    norm="${entry%/}"
    [ -z "$norm" ] && norm="/"
    if [ "$norm" != "${bin_dir%/}" ]; then
        dedup_path="${dedup_path}:${entry}"
    fi
done
IFS="$old_ifs"
PATH="$dedup_path"
export PATH

no_modify="${BSF_NO_MODIFY_PATH:-0}"
if [ "$no_modify" != "1" ] && [ "$no_modify" != "true" ] && [ "$no_modify" != "TRUE" ] && [ -n "${HOME:-}" ] && [ -d "$HOME" ]; then
    profile_line="export PATH=\"$bin_dir:\$PATH\" # bloodforce"
    updated_rc=""
    for rc in "$HOME/.zshrc" "$HOME/.bashrc" "$HOME/.profile"; do
        if [ -f "$rc" ]; then
            if ! grep -Fq "$bin_dir" "$rc" 2>/dev/null; then
                printf '\n%s\n' "$profile_line" >> "$rc"
                updated_rc="$rc"
            else
                updated_rc="$rc"
            fi
            break
        fi
    done
    if [ -z "$updated_rc" ]; then
        printf '%s\n' "$profile_line" >> "$HOME/.profile"
    fi
fi

others=""
IFS=":"
for entry in $PATH; do
    [ -z "$entry" ] && continue
    cand="${entry%/}/bsf"
    if [ -f "$cand" ] && [ -x "$cand" ]; then
        cand_dir="$(cd "${entry%/}" 2>/dev/null && pwd -P || printf '%s' "${entry%/}")"
        cand_real="$cand_dir/bsf"
        if [ "$cand_real" != "$bin_dir/bsf" ]; then
            if [ -z "$others" ]; then others="$cand"; else others="$others, $cand"; fi
        fi
    fi
done
IFS="$old_ifs"
if [ -n "$others" ]; then
    echo "warning: other 'bsf' binaries found on PATH (remove to prevent shadowing in new shells): $others" >&2
fi

reported="$(bsf --version)"
if [ "$reported" != "bsf $ver" ]; then
    echo "error: expected 'bsf $ver' on PATH, got '$reported'" >&2
    exit 1
fi

echo "Installed $reported to $bin_dir/bsf"
echo "Ensure '$bin_dir' precedes older entries in current shell: export PATH=\"$bin_dir:\$PATH\""
echo "Next: bsf doctor | bsf ctx -o <org-alias> | bsf init --mcp cursor -o <org-alias>"
