#!/usr/bin/env bash
# Only needed for the optional isolated SIP test. Bind RTP to loopback too.
set -euo pipefail
cd "$(dirname "$0")/.."
src="$PWD/.local/sip-src"
mkdir -p .local/bin
if [ ! -d "$src" ]; then
  git clone --depth=1 --branch v1.29.0 https://github.com/livekit/sip.git "$src"
fi
test "$(git -C "$src" rev-parse HEAD)" = b23c44bdd176384b5c80d8f0ecd3bb0d92b909dc
git -C "$src" diff --quiet HEAD
pkg-config --exists opus opusfile soxr
.venv/bin/python - <<'PY'
import json,pathlib
root=pathlib.Path(".local").resolve()
source=root/"sip-src/pkg/sip/media_port.go"
dst=root/"loopback.go"
text=source.read_text()
old="netip.AddrFrom4([4]byte{0, 0, 0, 0})"
assert text.count(old)==1
dst.write_text(text.replace(old,'netip.MustParseAddr("127.0.0.1")'))
(root/"overlay.json").write_text(json.dumps({"Replace":{str(source):str(dst)}}))
PY
(cd "$src" && go build -p 2 -trimpath -overlay ../overlay.json -o ../bin/sip-loopback ./cmd/livekit-sip)
