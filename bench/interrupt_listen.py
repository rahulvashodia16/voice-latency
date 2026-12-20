"""Build a standalone two-track interruption review from verified caller recordings."""

import argparse
import html
import json
from pathlib import Path

import soundfile as sf

from bench.compare_audio import preview
from bench.interruptions import assess, evidence

HEADER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Interruption review</title>
<style>
* {box-sizing:border-box} body {background:#f6f4ee;color:#182f32;margin:auto;max-width:1080px;
font:16px/1.55 system-ui,sans-serif;padding:clamp(18px,4vw,52px)} h1,h2,h3,p{margin:0}
header{margin:18px 0 28px;max-width:70ch}h1 {font-size:clamp(2rem,5vw,3.5rem);letter-spacing:-.045em;
line-height:1.04;margin:14px 0 20px} h2{letter-spacing:-.035em} header small,footer{color:#4e6765}
header small{font-weight:700;text-transform:uppercase;letter-spacing:.14em}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,380px),1fr));gap:18px}
article{min-width:0;border:1px solid #ced9d3;padding:clamp(16px,3vw,26px);background:#fff;border-radius:16px}
audio{display:block;width:100%;margin:16px 0 10px}section{border-top:1px solid #dae4e0;margin-top:22px;padding-top:20px}
button{color:white;background:#075e54;border:0;border-radius:6px;font:inherit;font-weight:600;min-height:44px;
padding:10px 16px;cursor:pointer}button:hover{background:#004a42}button:focus-visible {outline:3px solid #ad6410;
outline-offset:3px}big{font-size:1.6rem;font-weight:650;color:#075e54;display:inline-block;margin:12px 6px 0 0}
p{margin:10px 0} article p{min-height:3.2em} footer{font-size:.93rem;margin:20px auto}
</style></head><body><header><small>Voice lab &nbsp; / &nbsp; Listening test</small>
<h1>Interrupting a repeat question</h1>
<p>Listen to the whole call or jump to a correction or a stop. The delay shown is how long the earlier
voice remained audible after the first new caller sound. A new answer has a separate clock that begins
when the caller finishes.</p></header><main>"""
FOOTER = """</main>
<footer>Both original channels are mixed at equal gain. The listening copy keeps every pause.
Timing comes from the two separate lossless channels. These development calls use a synthetic
caller on this Mac. No network connection is required.</footer>
<p id="error" role="status"></p>
<script>
const tracks=[...document.querySelectorAll("audio")];
for(const track of tracks)track.addEventListener("play",()=>{for(const other of tracks)if(track!==other)other.pause()});
for(const b of document.querySelectorAll("button"))b.addEventListener("click",async()=>{
 const audio=b.closest("article").querySelector("audio");const err=document.getElementById("error");
 try{err.textContent="";audio.currentTime=Number(b.dataset.from);await audio.play()}
 catch(e){err.textContent="Playback failed. Open this file in a browser that plays MP3 audio."}
});
</script></body></html>"""


def section(item, grade):
    result = assess(item, grade)
    if not item["aligned"] or item["lead"] is None or result["kind"] == "acknowledgment":
        raise ValueError("Expected a verified interruption with a preceding sound")
    action = "correction" if grade["kind"] == "replacement" else "stop"
    seek = max(0, item["lead"] / item["rate"] - 0.45)
    ms = result["old_ends_ms"]
    response = result.get("replacement_ms")
    onset = "" if response is None else f"<div>Next answer started after {response:,.0f} ms</div>"
    return (
        f'<section><button type="button" data-from="{seek:.6f}">▶ &nbsp; Hear the {action}</button>'
        f"<div><big>{ms:g} ms</big> of old speech</div>{onset}"
        f"<p>{html.escape(grade['note'])}</p></section>"
    )


def build(folders, decisions, dest):
    grades = json.loads(decisions.read_text())
    seen = set()
    cards = []
    for folder in folders:
        items = list(evidence(folder))
        if not items or any(i["missing"] for i in items):
            raise ValueError("Use full recordings only")
        for label in sorted({i["worker"] for i in items}):
            group = [i for i in items if i["worker"] == label]
            if Path(label).name != label:
                raise ValueError("Bad worker")
            parts = []
            for item in group:
                key = item["key"]
                if key in seen:
                    raise ValueError("Repeated decision")
                seen.add(key)
                parts.append(section(item, grades[key]))
            pcm, rate = sf.read(folder / (label + ".flac"), dtype="int16")
            encoded = preview(pcm, rate)["mp3"]
            name = {"livekit": "LiveKit", "pipecat": "Pipecat"}[label]
            cards.append(
                f"<article><h2>{name}</h2>"
                f'<audio aria-label="{name} full call" controls preload="auto" '
                f'src="data:audio/mpeg;base64,{encoded}"></audio>{"".join(parts)}</article>'
            )
    if not cards or seen != set(grades):
        raise ValueError("Unmatched decisions")
    with dest.open("x", encoding="utf-8") as output:
        output.write(HEADER + "".join(cards) + FOOTER)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("decisions", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("folders", type=Path, nargs="+")
    build(**vars(p.parse_args()))
