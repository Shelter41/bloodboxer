#!/bin/sh
# Build the release archive and its checksum in dist/. Needs Docker with BuildKit.
set -eu
case "${1:-}" in
    "") ;;
    --help) echo "Usage: $0"; exit 0 ;;
    *) echo "Usage: $0" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/.."
docker build --platform linux/amd64 -f Dockerfile.release --output type=local,dest=dist .
version=$(sed -n 's/^priv const VERSION: str = "\(.*\)"$/\1/p' api_config.blood)
echo "Built v$version"
cat dist/SHA256SUMS
