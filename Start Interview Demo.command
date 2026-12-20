#!/bin/zsh
set -eu
cd "${0:A:h}"
umask 077
export PATH="$PWD/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
url=http://127.0.0.1:8793
ready_for_demo() {
  /usr/bin/curl -q -fsS --noproxy '*' --max-time 2 "$url/api/status" 2>/dev/null |
    /usr/bin/grep -q '"reference_mode": true'
}
open_demo() {
  print "Live call page  $url/#live"
  if [[ "${1:-}" != --no-open ]]; then
    /usr/bin/open -a 'Google Chrome' "$url/#live" || print 'Open the link in Chrome.'
  fi
}
if ready_for_demo; then
  open_demo "${1:-}"
  exit 0
fi
if [[ ! -x .venv/bin/python || ! -x workers/pipecat/.venv/bin/python || ! -x workers/livekit/.venv/bin/python || ! -f client/dist/index.html || ! -f bench/adapter/conversations.gguf || ! -f .local/models/qwen.gguf || ! -d .local/models/parakeet || ! -d .local/models/phonon ]] || ! command -v llama-server >/dev/null; then
  print 'Run make setup-local and make build in this folder first. See README.md for Mac prerequisites.'
  exit 1
fi
if [[ "${1:-}" != --no-open ]]; then
  (
    for attempt in {1..60}; do
      if ready_for_demo; then
        open_demo
        exit 0
      fi
      sleep 0.25
    done
    print 'Could not confirm the demo server started. Check the output above.'
  ) &
fi
print 'Local voice demo. Enter facts in Call context, use headphones and press Start call. Ctrl+C stops the server.'
exec .venv/bin/python -m control.app --local --reference-mode --port 8793
