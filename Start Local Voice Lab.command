#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="$PWD/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
umask 077
url=http://127.0.0.1:8788
voice_lab_ready() {
  /usr/bin/curl -q -fsS --noproxy '*' --max-time 2 "$url/api/status" 2>/dev/null |
    /usr/bin/grep -q '"local": true'
}
open_voice_lab() {
  /usr/bin/open -a 'Google Chrome' "$url/#live" || print "Open $url/#live in Chrome."
}
if voice_lab_ready; then
  open_voice_lab
  exit 0
fi
if [[ ! -x .venv/bin/python || ! -f .local/models/qwen.gguf || ! -f client/dist/index.html ]] || ! command -v llama-server >/dev/null; then
  print 'Run make setup-local in this folder first. See README.md for the Mac prerequisites.'
  exit 1
fi
(
  for attempt in {1..40}; do
    if voice_lab_ready; then
      open_voice_lab
      exit 0
    fi
    sleep 0.25
  done
) &
print 'Use headphones. Click Start call when ready. Ctrl+C stops the local server.'
exec .venv/bin/python -m control.app --local --port 8788
