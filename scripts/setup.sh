#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
for cmd in uv npm; do
  command -v "$cmd" >/dev/null || { echo "Install $cmd first" >&2; exit 1; }
done
case "${1:-}" in
  ""|--review|--hybrid) ;;
  --local)
    command -v llama-server >/dev/null || { echo "Install llama.cpp first (brew install llama.cpp)." >&2; exit 1; }
    ;;
  *) echo "Usage: scripts/setup.sh [--review|--local|--hybrid]" >&2; exit 2 ;;
esac
mode="${1:-}"
install_env() (
  cd "$1"
  if [ ! -x .venv/bin/python ]; then
    uv --no-config venv --python 3.12 .venv
  fi
  .venv/bin/python -c 'import sys; assert sys.version_info[:2]==(3,12), "Use Python 3.12"'
  deps=(requirements.lock)
  if { [ "$mode" = --local ] || [ "$mode" = --hybrid ]; } && [ "$1" != . ]; then
    deps+=(../../scripts/local-requirements.txt)
  fi
  uv --no-config pip sync --default-index https://pypi.org/simple --python .venv/bin/python "${deps[@]}"
  uv --no-config pip check --python .venv/bin/python
)
install_env .
(cd client && npm ci --no-audit --no-fund && npm run build)
if [ "${1:-}" = "--review" ]; then
  echo "Ready. Run make review."
  exit 0
fi
install_env workers/livekit
install_env workers/pipecat
if [ -z "${CHROMIUM_PATH:-}" ]; then
  .venv/bin/python -m playwright install chromium --only-shell
fi
server="${LIVEKIT_SERVER:-$(command -v livekit-server || true)}"
if [ -z "$server" ] && [ -x .local/bin/livekit-server ]; then
  server=.local/bin/livekit-server
fi
if [ -z "$server" ]; then
  echo "Install livekit-server or set LIVEKIT_SERVER. The saved results work with make review." >&2
  exit 1
fi
"$server" --version
if [ "$mode" = --hybrid ]; then
  .venv/bin/python scripts/models.py --speech-only
  echo "Ready for the optional hybrid comparison."
  exit 0
fi
if [ "$mode" = --local ]; then
  .venv/bin/python scripts/models.py
  if [ "$(uname -s)" = Darwin ] && xcrun --find swiftc >/dev/null 2>&1; then
    bash scripts/build_tagger.sh || echo "Optional grammar detector unavailable. Balanced mode still works."
  fi
  echo "Ready. Run make local."
  exit 0
fi
echo "Ready. Run make check."
