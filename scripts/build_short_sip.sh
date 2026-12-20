#!/usr/bin/env bash
# Optional loopback bridges. Leave the standard bridge, source tree and Go module cache alone.
set -euo pipefail
mode=short
if [[ ${1:-} == --pcm ]]; then mode=pcm; shift; fi
[[ $# == 0 ]] || { echo "Usage: bash scripts/build_short_sip.sh [--pcm]"; exit 2; }
cd "$(dirname "$0")/.."
test -x .local/bin/sip-loopback || { echo "Run bash scripts/build_sip.sh first."; exit 1; }
src="$PWD/.local/sip-src"
test "$(git -C "$src" rev-parse HEAD)" = b23c44bdd176384b5c80d8f0ecd3bb0d92b909dc
git -C "$src" diff --quiet HEAD
.venv/bin/python - "$mode" <<'PY'
import json,pathlib,shutil,subprocess,sys
mode=sys.argv[1]
root=pathlib.Path(".local").resolve()
folder=root/"sip-src/pkg/sip"
mapping={}
for name,start,replacement in [
    ('media_port.go','netip.AddrFrom4([4]byte{0, 0, 0, 0})','netip.MustParseAddr("127.0.0.1")'),
    ('room.go','mixer.WithStats(&st.Mixer), mixer.WithOutputChannel()',
     'mixer.WithStats(&st.Mixer), mixer.WithInputBufferFrames(3), mixer.WithOutputChannel()'),
]:
    source=folder/name
    target=root/(mode+"-"+name)
    text=source.read_text()
    if text.count(start)!=1:raise ValueError(f"Unexpected SIP version at {source}")
    text=text.replace(start,replacement)
    if mode=="pcm" and name=="room.go":
        old="return r.NewParticipantTrack(RoomSampleRate)"
        assert text.count(old)==1
        text=text.replace(old,"return msdk.FullFrames(&pcmInput{room: r}, RoomSampleRate/100), nil")
        text=text.replace('import (','import (\n\t"encoding/binary"',1)
        text+=pathlib.Path("scripts/pcm_input.go.inc").read_text()
    target.write_text(text)
    mapping[str(source)]=str(target)
if mode=="pcm":
    # Start on the first 20 ms frame on loopback. Keep the full three-frame jitter capacity.
    path=subprocess.check_output(
        ["go","list","-f","{{.Dir}}","github.com/livekit/media-sdk/mixer"],
        text=True,cwd=root/"sip-src").strip()
    module=root/"pcm-media-sdk"
    shutil.copytree(pathlib.Path(path).parent,module,dirs_exist_ok=True,copy_function=shutil.copyfile)
    for ext in ("mod","sum"):
        shutil.copyfile(root/("sip-src/go."+ext),root/("pcm."+ext))
    subprocess.run(["go","mod","edit","-modfile=../pcm.mod",
                    "-replace=github.com/livekit/media-sdk="+str(module)],check=True,cwd=root/"sip-src")
    source=module/"mixer/mixer.go"
    start="m.inputBufferMin = frames/2 + 1"
    text=source.read_text()
    if text.count(start)!=1:raise ValueError("Unexpected mixer version")
    source.write_text(text.replace(start,"m.inputBufferMin = 1"))
(root/(mode+'-overlay.json')).write_text(json.dumps({"Replace":mapping}))
PY
opts=(-p 2 -trimpath -overlay "../$mode-overlay.json")
if [[ $mode == pcm ]]; then opts+=(-modfile=../pcm.mod); fi
(cd "$src" && go build "${opts[@]}" -o "../bin/sip-loopback-$mode" ./cmd/livekit-sip)
