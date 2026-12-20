#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="$PWD/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
umask 077
url=http://127.0.0.1:8791
cloud_lab_ready() {
  /usr/bin/curl -q -fsS --noproxy '*' --max-time 2 "$url/api/status" 2>/dev/null |
    /usr/bin/grep -q '"cloud": true'
}
open_cloud_lab() {
  /usr/bin/open -a 'Google Chrome' "$url/#live" || print "Open $url/#live in Chrome."
}
if cloud_lab_ready; then
  open_cloud_lab
  exit 0
fi
if [[ ! -x .venv/bin/python || ! -f client/dist/index.html ]]; then
  print 'Run make setup and make build first.'
  exit 1
fi
(
  for attempt in {1..60}; do
    if cloud_lab_ready; then
      open_cloud_lab
      exit 0
    fi
    sleep 0.25
  done
) &
print 'Use headphones. Click Start call to connect to Deepgram, OpenAI and ElevenLabs. Ctrl+C stops the server.'
if [[ -f .env ]]; then
  exec .venv/bin/python -u -m control.with_keys control.app --cloud --port 8791
fi
if [[ -f .local/with_keys.py ]]; then
  exec .venv/bin/python -u .local/with_keys.py control.app --cloud --port 8791
fi
exec .venv/bin/python -m control.app --cloud --port 8791
