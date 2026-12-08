#!/usr/bin/env sh
set -e
cd "$(dirname "$0")/.."
cargo build --release --manifest-path client/Cargo.toml
mkdir -p dist
cp client/target/release/pulse-client dist/pulse-client
echo "完成：dist/pulse-client"
