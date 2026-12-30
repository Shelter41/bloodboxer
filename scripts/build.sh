#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p build
blood=$(./scripts/setup.sh)
"$blood" --version
"$blood" build --release -o build/bloodboxer
