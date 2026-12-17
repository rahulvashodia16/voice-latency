"""Rebuild public artifacts from raw caller recordings and worker events, offline."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from pathlib import Path
import shutil

import numpy as np
import soundfile as sf

from bench.run import ROOT, OUT, digest, save_json, summarize as score
from bench.stats import group, quantile, summarize, paired

DEST=ROOT/"results"
NAMES={"pipecat":"Pipecat","livekit":"LiveKit","livekit_realtime":"Realtime"}
ROUTES={"pcm":"16 kHz","pcmu":"8 kHz phone","impaired":"8 kHz + delay"}
MODES={"A":"Baseline","B1":"Eager 0.60","B2":"Eager 0.40","C1":"End 0.50","C2":"End 0.90",
       "E":"Eager speech","F":"Early synthesis","N":"No preparation"}
PHASES={
    "confirm":("Held-out test","Both agents heard the same 24 questions in five matched blocks. The settings were fixed before these calls."),
    "screen":("Turn detection","The same 12 questions per setting. Eager starts preparing sooner. End changes when a turn is final."),
    "realtime_control":("Realtime eagerness","OpenAI Realtime answered directly through LiveKit. Each eagerness level received the same 12 questions."),
    "phone":("Phone simulation","Three local WebSocket paths. The last adds 50 ms each way, up to 8 ms of jitter and 1% frame loss. No carrier was involved."),
    "preempt":("Early speech","LiveKit prepared text or text and speech during an early turn prediction. Both use the same final threshold."),
    "predict":("Longer questions","A separate experiment on longer questions. The draft is prepared while the caller speaks. Changes of intent must discard it."),
}


def write_csv(path,rows):
    keys=list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=keys)
        writer.writeheader()
        for r in rows:
            # Provider text should stay text when imported by a spreadsheet.
            writer.writerow({k:("'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v)
                             for k,v in r.items()})


def extract(folder,archive):
    r=score(folder)
    h=json.loads((folder/"record.json").read_text())
    events=[json.loads(line) for line in (folder/"events.jsonl").read_text().splitlines()]
    clock=h.get("clock") or {}
    packets=[p for e in events for p in e.get("packets",[])]
    if packets and any(p[1]!=1280 for p in packets):
        raise ValueError(f"Unexpected STT batch in {folder}")
    tags={k:r[k] for k in ("trial_id","session_id","clip_id","pair_id","worker")}
    for event in events:
        if event["trial_id"]!=r["trial_id"] or event["session_id"]!=r["session_id"]:
            raise ValueError("Event belongs to the wrong session")
        archive.write(json.dumps({**tags,**event},separators=(",",":"))+"\n")
    accepted=next((e for e in events if e["event"]=="realtime_settings"),{})
    if r["condition"]=="D" and r.get("ready_ms") is not None and (
        accepted.get("type")!="semantic_vad" or accepted.get("eagerness")!=r["semantic_vad_eagerness"]
    ):
        raise ValueError(f"Unverified Realtime configuration in {folder}")
    config=next((e for e in events if e["event"]=="config"),{})
    native=r["worker"]=="livekit_realtime"
    agent_audio={e.get("attempt_id") for e in events if e["event"]=="answer" and e.get("text")}
    unused={e.get("attempt_id") for e in events if e["event"]=="generated"}-agent_audio
    discarded=sum(e.get("output_tokens",0) for e in events if e["event"]=="usage" and e["attempt_id"] in unused)
    first=lambda k:next((e["ns"] for e in events if e["event"]==k),None)
    def span(a,b):
        t0,t1=first(a),first(b)
        return round((t1-t0)/1e6,2) if t0 and t1 else None
    slot=h["fixture"]
    r.update(utc=h["utc"],question=slot["text"],goal=slot["goal"],caller_voice=slot["voice"],
        input_sha256=slot["sha256"],stereo_sha256=h.get("recording_sha256"),rate=clock.get("rate"),
        input_end_frame=clock.get("inputEnd"),sink=clock.get("sink","device" if clock.get("stamps") else None),
        accepted_eagerness=accepted.get("eagerness"),realtime_model=accepted.get("model"),
        stt_url=config.get("stt_url"),stt_s=len(packets)*.04,packet_ms=40 if packets else None,
        wire_cadence_ms=quantile(np.diff([p[0] for p in packets])/1e6),
        text_buffer_ms=span("first_token","synthesis_input"),
        model_to_audio_ms=span("llm_request","voiced_pcm"),
        turn_to_audio_ms=span("provider_end","voiced_pcm"),
        generated_without_answer=len(unused),uncommitted_output_tokens=discarded,
        confirmed_prep=any(e["event"]=="prediction_accepted" for e in events),
        discarded_prep=any(e["event"]=="prediction_discarded" for e in events))
    if clock.get("network"):
        r.update({k:v for k,v in clock["network"].items() if k!="format"})
    if not native:
        r.update(estimated_stt_usd=round(r["stt_s"]*.0077/60,8),
                 estimated_tts_usd=round(r["tts_chars"]*.04/1000,8),
                 estimated_llm_usd=round((r["input_tokens"]*.4+r["output_tokens"]*1.6)/1e6,8))
        r["estimated_usd"]=round(sum(v for k,v in r.items() if k.startswith("estimated_")),8)
    return r


def audio_preview(row,dest):
    folder=OUT/row["phase"]/row["trial_id"]
    meta=json.loads((folder/"record.json").read_text())
    pcm,sr=sf.read(folder/"call.wav")
    blocks=350
    peaks=np.max(np.abs(pcm[:len(pcm)//blocks*blocks].reshape(blocks,-1,2)),axis=1)
    series=np.sqrt(peaks/np.maximum(np.max(peaks,axis=0),.02)).round(3).T.tolist()
    target=dest/"audio"/(row["trial_id"]+".wav")
    shutil.copyfile(folder/"call.wav",target)
    return dict(id=row["trial_id"],worker=row["worker"],question=row["question"],answer=row["answer"],
        gap=row["first_speech_ms"],status=row["status"],end=row["input_end_frame"]/len(pcm),
        first=row["onset_frame"]/len(pcm) if row["onset_frame"] is not None else None,
        history=meta["fixture"]["history"],seconds=len(pcm)/sr,peaks=series)


def representatives(rows):
    """Show the valid answer nearest the median for each group, plus a failure."""
    selected=[]
    for section in rows:
        valid=[r for r in section if r["valid"]]
        if valid:
            middle=quantile([r["first_content_ms"] for r in valid])
            selected.append(min(valid,key=lambda r:abs(r["first_content_ms"]-middle)))
    bad=next((r for section in rows for r in section if r["early"] and r.get("first_speech_ms") is not None),None)
    if bad:
        selected.append(bad)
    return selected


def dashboard(phase,rows,dest):
    title,description=PHASES[phase]
    keys={"realtime_control":"semantic_vad_eagerness","phone":"route"}.get(phase,"condition")
    sections=group(rows,"worker",keys)
    order=list(ROUTES) if phase=="phone" else ["low","medium","high"] if phase=="realtime_control" else list(MODES)
    def by(key):
        return (key[0],order.index(key[1]) if key[1] in order else 99)
    result=[]
    for worker,setting in sorted(sections,key=by):
        part=sections[(worker,setting)]
        label=ROUTES.get(setting,MODES.get(setting,setting.capitalize()))
        metrics=summarize(part)
        estimated=round(sum(r.get("estimated_usd",0) for r in part),5)
        if worker!="livekit_realtime":
            metrics.update(estimated_usd=estimated,estimated_per_valid_usd=round(estimated/metrics["valid"],5)
                           if metrics["valid"] else None)
        metrics.update(worker=worker,label=f"{NAMES[worker]} · {label}",setting=setting)
        result.append(metrics)
    examples=representatives([sections[k] for k in sorted(sections,key=by)])
    return dict(title=title,description=description,phase=phase,rows=result,
                trials=[audio_preview(r,dest) for r in examples])


def comparisons(rows):
    stats={}
    for (phase,),part in group(rows,"phase").items():
        if phase=="confirm":
            stats["held_out"]=paired(part)
            stats["sessions"]={s:{w:summarize(items) for (w,),items in group(block,"worker").items()}
                               for (s,),block in group(part,"session_block").items()}
        if phase=="phone":
            for (w,),items in group(part,"worker").items():
                for route,ref in [("pcmu","pcm"),("impaired","pcmu"),("impaired","pcm")]:
                    stats[f"phone_{w}_{route}_{ref}"]=paired(items,"route",route,ref)
        if phase in ("screen","realtime_control","predict","preempt"):
            for (w,),items in group(part,"worker").items():
                key="semantic_vad_eagerness" if phase=="realtime_control" else "condition"
                ref={"screen":"A","realtime_control":"medium","predict":"N","preempt":"B2"}[phase]
                aligned=[dict(r,pair_id=r["clip_id"]) for r in items]
                for mode in sorted({r[key] for r in items}-{ref}):
                    stats[f"{phase}_{w}_{mode}_{ref}"]=paired(aligned,key,mode,ref)
        if phase=="barge":
            for (w,),items in group(part,"worker").items():
                stats["barge_"+w]=dict(attempts=len(items),recovered=sum(r.get("recovered",False) for r in items),
                    stop_p50=quantile([r.get("stop_ms") for r in items]),
                    delay_p50=quantile([r.get("interrupt_delay_ms") for r in items]),
                    recovery_p50=quantile([r.get("recovery_ms") for r in items]))
    return stats


def export(partial=False,dest=DEST):
    dest.mkdir(exist_ok=True,parents=True)
    (dest/"audio").mkdir(exist_ok=True)
    (dest/"manifests").mkdir(exist_ok=True)
    rows=[]
    views=[]
    with gzip.open(dest/"events.jsonl.gz","wt") as archive:
        for phase in [*PHASES,"barge"]:
            source=OUT/phase
            if not (source/"manifest.json").exists():
                if partial or phase in ("predict","preempt"):continue
                raise FileNotFoundError(f"Missing {phase}")
            manifest=json.loads((source/"manifest.json").read_text())
            part=[]
            for planned in manifest["plan"]:
                folder=source/planned["trial_id"]
                if not (folder/"record.json").exists() and partial:
                    continue
                row=extract(folder,archive)
                if any(row.get(k)!=v for k,v in planned.items() if k!="status"):
                    raise ValueError(f"Trial mismatch {folder.name}")
                part.append(row)
            if part and phase!="barge":
                views.append(dashboard(phase,part,dest))
            rows.extend(part)
            save_json(dest/"manifests"/(phase+".json"),manifest)
            print(phase,len(part),flush=True)
    if len({r["trial_id"] for r in rows})!=len(rows):
        raise ValueError("Repeated trial identifier")
    if not partial and {r["trial_id"] for r in rows if r["phase"] in {"screen","confirm","realtime_control"}}!={f"T{i:03}" for i in range(1,397)}:
        raise ValueError("Incomplete main experiment")
    write_csv(dest/"attempts.csv",rows)
    write_csv(dest/"groups.csv",[dict(phase=g["phase"],**r) for g in views for r in g["rows"]])
    save_json(dest/"dashboard.json",views)
    save_json(dest/"comparisons.json",comparisons(rows))
    save_json(dest/"versions.json",{str(p.relative_to(ROOT)):digest(p) for p in
        [ROOT/"bench/scoring.py",ROOT/"bench/export.py",ROOT/"bench/stats.py",ROOT/"client/public/duplex.js"]})
    for name in ["freeze.json","calibration/results.json","calibration_device/results.json","phone_calibration/results.json",
                 "flux-pilot/samples.jsonl","model-pilot/samples.jsonl"]:
        if (OUT/name).is_file():
            shutil.copyfile(OUT/name,dest/name.replace("/","_"))
    return rows


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--partial",action="store_true",help="Preview a work in progress.")
    args=parser.parse_args()
    export(args.partial)
