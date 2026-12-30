#!/bin/sh
# Install a checksum-pinned compiler locally. No changes to a user's PATH.
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n 's/^ *toolchain: "\([^"]*\)".*/\1/p' package.blood)
case "$(uname -sm)" in
  "Linux x86_64") platform=linux-x86_64 ;;
  "Darwin arm64") platform=macos-arm64 ;;
  *) echo "Supported build hosts are Linux x86-64 and macOS arm64" >&2; exit 1 ;;
esac
name="blood-$version-$platform.tar.gz"
sha=$(awk -v name="$name" '$2 == name { print $1 }' scripts/toolchains.sha256)
[ -n "$sha" ] || { echo "No pinned checksum for $name" >&2; exit 1; }
cache=${XDG_CACHE_HOME:-"$HOME/.cache"}/bloodboxer
mkdir -p "$cache"
dest="$cache/$name.sdk"
if [ ! -x "$dest/blood" ]; then
    tmp=$(mktemp -d "$cache/setup.XXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    curl --fail --location --silent --show-error --retry 3 \
        "https://github.com/anomalyco/blood/releases/download/v$version/$name" -o "$tmp/$name"
    if command -v sha256sum >/dev/null; then
        printf '%s  %s\n' "$sha" "$tmp/$name" | sha256sum -c - >&2
    else
        printf '%s  %s\n' "$sha" "$tmp/$name" | shasum -a 256 -c - >&2
    fi
    mkdir "$tmp/sdk"
    tar -xzf "$tmp/$name" -C "$tmp/sdk"
    test -x "$tmp/sdk/blood"
    mv "$tmp/sdk" "$dest"
fi
echo "$dest/blood"
