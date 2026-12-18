"""Make a self-contained, offline version of the same results page."""

import json
import subprocess
from base64 import b64encode

from bench.export import DEST
from control.rooms import ROOT


def safe(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")


def build():
    client = ROOT / "client"
    bundle = ROOT / ".local/review.js"
    bundle.parent.mkdir(exist_ok=True)
    subprocess.run(
        [
            client / "node_modules/.bin/esbuild",
            "src/app.ts",
            "--bundle",
            "--minify",
            "--format=iife",
            "--outfile=" + str(bundle),
        ],
        cwd=client,
        check=True,
    )
    report = json.loads((DEST / "dashboard.json").read_text())
    clips = {}
    for section in report:
        for call in section.get("dialogues", []):
            name = call["id"]
            data = (DEST / "audio" / (name + ".wav")).read_bytes()
            clips[name] = "data:audio/wav;base64," + b64encode(data).decode("ascii")
        for t in section["trials"]:
            name = t["id"]
            mp3 = subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    str(DEST / "audio" / (name + ".wav")),
                    "-ar",
                    "24000",
                    "-codec:a",
                    "libmp3lame",
                    "-b:a",
                    "96k",
                    "-f",
                    "mp3",
                    "pipe:1",
                ]
            )
            clips[name] = "data:audio/mpeg;base64," + b64encode(mp3).decode("ascii")
    assert clips, "Export results before building the offline page"
    javascript = bundle.read_text().replace("</script", "<\\/script")
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src data:">
<title>Half Second · Voice response results</title>
<style>{bundle.with_suffix(".css").read_text()}</style></head>
<body><main id="app"></main><script id="evidence" type="application/json">{safe(report)}</script>
<script id="media" type="application/json">{safe(clips)}</script>
<script>{javascript}</script></body></html>"""
    path = DEST / "Listen.html"
    path.write_text(html)
    print(path.name, len(clips), "clips", len(html) // 1024, "KiB")


if __name__ == "__main__":
    build()
