"""Run a fully paired screening, semantic VAD control, or frozen confirmation."""
from __future__ import annotations
import argparse
import asyncio
import csv
import hashlib
import json
import os
import platform
import re
import time
from datetime import datetime,timezone
from pathlib import Path
from importlib.metadata import version

import numpy as np
import soundfile as sf

from bench.browser import Browser
from bench.fixtures import FIXTURES
from bench.scoring import analyze, stages
from control.rooms import Lab,ROOT
from workers.common import PROMPT,CHAT_MODEL,STT_MODEL,VOICE,TTS_MODEL,SETTINGS

PLAN=ROOT/"bench/plan.csv"
OUT=ROOT/"runs"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_json(path,content):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(content,indent=2,allow_nan=False)+"\n")
    tmp.replace(path)


def trial_list(phase,freeze=None):
    if phase=="pilot":
        variants=[("livekit","A","dev-simple-01"),("pipecat","A","dev-simple-01"),
                  ("pipecat","B2","dev-unclear-01"),("livekit","B2","dev-unclear-01"),
                  ("livekit_realtime","D","dev-simple-01")]
        return [dict(trial_id=f"P{i+1:02}",phase=phase,session_block="pilot",pair_id=f"pilot-{clip}",
                     worker=w,clip_id=clip,category=clip.split("-")[1],condition=c,
                     semantic_vad_eagerness="high" if c=="D" else "n/a") for i,(w,c,clip) in enumerate(variants)]
    with PLAN.open() as f:
        rows=[row for row in csv.DictReader(f) if row["phase"]==phase]
    if phase=="confirm":
        if not freeze:
            raise ValueError("Confirmation requires a frozen choice for both workers")
        for r in rows:
            c=freeze["conditions"][r["worker"]]
            final,eager=SETTINGS[c]
            r.update(condition=c,eot_threshold=final,eager_eot_threshold=eager or "off")
    return rows


def summarize(folder):
    events=[json.loads(x) for x in (folder/"events.jsonl").read_text().splitlines()]
    h=json.loads((folder/"record.json").read_text())
    row=h["row"].copy()
    row.pop("status",None)
    row.update(route=h["route"],session_id=h["session_id"],ready_ms=h.get("ready_ms"),
               elapsed_s=h["elapsed_s"],**stages(events))
    if (folder/"call.wav").exists():
        pcm,sr=sf.read(folder/"call.wav",dtype="int16")
        if sr!=h["clock"]["rate"] or len(pcm)!=h["clock"]["samples"]:
            raise ValueError("file and clock mismatch")
        if digest(folder/"call.wav")!=h["recording_sha256"]:
            raise ValueError("recording hash mismatch")
        row.update(analyze(h["clock"],pcm,events,h["fixture"],h.get("interruption")))
    else:
        row.update(status="error",passed=False,valid=False,correct=False,early=False,
                   errors=",".join(e["kind"] for e in events if e.get("kind")))
    return row


async def one(lab,caller,root,row,index,*,route="browser",interrupt=None):
    folder=root/row["trial_id"]
    folder.mkdir(parents=True,exist_ok=True)
    if (folder/"record.json").exists():
        return summarize(folder)
    worker=row["worker"]
    w=lab.workers["livekit" if worker=="livekit_realtime" else worker]
    start=time.monotonic()
    clip=row["clip_id"]
    fixture=index[clip]
    if digest(FIXTURES/(clip+".wav"))!=fixture["sha256"]:
        raise ValueError("fixture changed")
    w.events=[]
    h=dict(row=row,route=route,session_id=None,fixture=fixture,
           utc=datetime.now(timezone.utc).isoformat(),clock=None)
    if interrupt:
        h["interruption"]=index[interrupt]
        if digest(FIXTURES/(interrupt+".wav"))!=index[interrupt]["sha256"]:
            raise ValueError("interruption fixture changed")
    failed=None
    try:
        info=await lab.start(worker,row["condition"],fixture["history"],
                    row["semantic_vad_eagerness"] if row["condition"]=="D" else "medium")
        h.update(lab.active_info)
        meta,data=await caller.capture(info,clip,fixture["end"],interrupt=interrupt)
        h["clock"]=meta
        sf.write(folder/"call.wav",data,meta["rate"],subtype="PCM_16")
        h["recording_sha256"]=digest(folder/"call.wav")
    except Exception as exc:
        if isinstance(exc,PermissionError) or "spending limit" in str(exc) or "Missing provider" in str(exc):
            raise
        failed=dict(event="runner_error",kind=type(exc).__name__,clock_id="controller",
                    ns=time.monotonic_ns())
        if "Audio clock discontinuity" in str(exc):
            failed["kind"]="ClockDiscontinuity"
        if os.environ.get("VOICE_DEBUG"):
            print("trial error",type(exc).__name__,str(exc).splitlines()[0][:120],flush=True)
    finally:
        await lab.stop()
    h["elapsed_s"]=round(time.monotonic()-start,3)
    if failed:
        if lab.active_info and lab.active_info.get("worker")==worker:
            h.update(lab.active_info)
        w.events.append(failed)
    with (folder/"events.jsonl").open("w") as f:
        for e in w.events:
            print(json.dumps({"trial_id":row["trial_id"],"session_id":h["session_id"],**e}),file=f)
    save_json(folder/"record.json",h)
    result=summarize(folder)
    save_json(folder/"score.json",result)
    return result


def manifest(browser,plan):
    return dict(created=datetime.now(timezone.utc).isoformat(),python=platform.python_version(),
        system=platform.system(),arch=platform.machine(),browser=browser.browser.version if hasattr(browser,"browser") else None,
        playwright=version("playwright"),server=browser.server_version,
        locks={k:digest(ROOT/k) for k in ["requirements.lock","workers/livekit/requirements.lock",
            "workers/pipecat/requirements.lock","client/package-lock.json"]},
        prompt=PROMPT,stt=STT_MODEL,llm=CHAT_MODEL,tts=TTS_MODEL,voice=VOICE,
        fixture_hash=digest(FIXTURES/"index.json"),schedule=digest(PLAN),
        worker_code={k:digest(ROOT/k) for k in ("workers/common.py","workers/livekit/agent.py","workers/pipecat/agent.py")},
        plan=plan)


async def execute(rows,root,*,paid,interrupt=None,caller_factory=Browser,route="browser"):
    root.mkdir(exist_ok=True,parents=True)
    index=json.loads((FIXTURES/"index.json").read_text())
    if interrupt or any(r["clip_id"].startswith("extra-") for r in rows):
        index.update(json.loads((FIXTURES/"extra.json").read_text()))
    consecutive=0
    async with Lab(paid=paid) as lab, caller_factory() as caller:
        manifest_path=root/"manifest.json"
        caller.server_version=lab.server_version
        config=manifest(caller,rows)
        if manifest_path.exists():
            existing=json.loads(manifest_path.read_text())
            for k in config.keys()-{"created","plan"}:
                if existing[k]!=config[k]:
                    raise ValueError("Cannot mix runs with different "+k)
            known={r["trial_id"]:r for r in existing["plan"]}
            if any(known.get(r["trial_id"])!=r for r in rows):
                raise ValueError("Unexpected trial in existing run")
        else:
            save_json(manifest_path,config)
        for r in rows:
            if "route" in r:
                caller.route=r["route"]
            result=await one(lab,caller,root,r,index,route=r.get("route",route),interrupt=interrupt)
            print(r["trial_id"],r["worker"],r["condition"],r["clip_id"],result["status"],
                  result.get("first_speech_ms"),result.get("answer",""),result.get("errors",""),flush=True)
            consecutive=consecutive+1 if result["status"] in ("error","silent") else 0
            if consecutive>=3:
                raise RuntimeError("Three consecutive failures. Inspect the traces before spending more.")
        print("Cents reserved across all runs",lab.budget.total(),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("phase",choices=["pilot","screen","confirm","realtime_control"])
    parser.add_argument("--name")
    parser.add_argument("--freeze",type=Path)
    parser.add_argument("--first",type=int,default=1)
    parser.add_argument("--last",type=int)
    parser.add_argument("--paid",action="store_true",required=True)
    a=parser.parse_args()
    name=a.name or a.phase
    if not re.fullmatch("[A-Za-z0-9_-]{1,64}",name):
        parser.error("invalid run name")
    choices=json.loads(a.freeze.read_text()) if a.freeze else None
    rows=trial_list(a.phase,choices)[a.first-1:a.last]
    if not rows:
        parser.error("Empty selection")
    asyncio.run(execute(rows,OUT/name,paid=a.paid))


if __name__=="__main__":
    main()
