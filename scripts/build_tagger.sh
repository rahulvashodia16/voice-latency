#!/usr/bin/env bash
# Optional local English grammar support. Leave existing binaries intact if compilation fails.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .local/bin
binary=.local/bin/voice-turn-tags
scratch="$(mktemp -d .local/bin/compile.XXXXX)"
trap 'rm -f "$scratch/voice-turn-tags"; rmdir "$scratch"' EXIT
xcrun swiftc -module-cache-path .local/swift-cache workers/turn_tags.swift -o "$scratch/voice-turn-tags"
test -n "$(printf '%s\n' 'Ready.' | "$scratch/voice-turn-tags")"
mv "$scratch/voice-turn-tags" "$binary"
