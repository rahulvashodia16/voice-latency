#!/bin/zsh
# Explicit experimental entry point. The ordinary cloud launcher stays unchanged.
set -eu
cd "${0:A:h}"
umask 077
export PATH="$PWD/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
url=http://127.0.0.1:8792
if [[ ! -x .venv/bin/python || ! -f client/dist/index.html ]]; then
  print 'Run make setup and make build first.'
  exit 1
fi
check_assisted_voice_lab() {
  local reply
  reply=$(/usr/bin/curl -q -fsS --noproxy '*' --max-time 2 "$url/api/status" 2>/dev/null) || return 1
  [[ "$reply" == *'"cloud": true'* && "$reply" == *'"strategy": "assisted"'* && "$reply" == *'"preview_asr": "v2-retry"'* ]]
}
open_assisted_voice_lab() {
  /usr/bin/open -a 'Google Chrome' "$url/#live" || print "Open $url/#live in Chrome."
}
if [[ "${1:-}" != --no-open ]]; then
  if check_assisted_voice_lab; then
    open_assisted_voice_lab
    exit 0
  fi
  (
    for attempt in {1..120}; do
      if check_assisted_voice_lab; then
        open_assisted_voice_lab
        exit 0
      fi
      sleep 0.25
    done
  ) &
fi
if [[ ! -f .local/models/parakeet-v2/encoder.int8.onnx ]]; then
  print 'Optional local preview is missing. Run .venv/bin/python -m scripts.alternate_asr v2 to install it.'
fi
print 'Experimental call with local speech previews. Use headphones.'
print 'Start call sends audio to Deepgram, text to OpenAI and replies to ElevenLabs. Charges apply.'
print "Open $url/#live in Chrome. Ctrl+C stops the server."
exec .venv/bin/python -u -m control.with_keys control.app --cloud --strategy assisted --preview-asr v2-retry --port 8792
