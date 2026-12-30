#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p build
docker build --platform linux/amd64 --iidfile build/image.id -t bloodboxer:local .
