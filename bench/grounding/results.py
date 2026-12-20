"""Check the text development screen, join assessment notes and choose one follow-up."""
import argparse
import csv
import hashlib
import json
import shutil
from pathlib import Path
from statistics import median

from bench.grounding.study import CASES, conversations
from control.rooms import CONVERSATION_ADAPTER, ROOT

DEST=ROOT/"results/on-device/grounding"
WEIGHTS={"base":None,"tuned":CONVERSATION_ADAPTER,"large":None,
         "candidate":Path(__file__).with_name("reference.gguf")}


def hash_file(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def load(folder,name):
    path=folder/(name+".csv")
    spec=json.loads(path.with_suffix(".json").read_text())
    check=dict(model=name,adapter_sha256=hash_file(WEIGHTS[name]) if WEIGHTS[name] else None,
               cases_sha256=hash_file(CASES),sha256=hash_file(path))
    if spec!=check:
        raise ValueError(f"Inputs or answers changed for {name}")
    with path.open() as f:
        raw=list(csv.DictReader(f))
    expected=[(mode,topic,str(i),q,criterion) for mode in ("original","reference")
              for topic,_,pairs in conversations() for i,(q,criterion) in enumerate(pairs,1)]
    for item,ref in zip(raw,expected,strict=True):
        if tuple(item[k] for k in ("mode","topic","turn","question","criterion"))!=ref:
            raise ValueError("Different conversation")
        if not (item["answer"] and item["model"]==name and
                0<float(item["first_token_ms"])<=float(item["first_phrase_ms"])):
            raise ValueError("Invalid timing or answer")
    return raw


def rank(rows):
    eligible=[r for r in rows if r["model"]!="large" and r["median_phrase_ms"]<200]
    if not eligible:
        raise ValueError("No fast variant qualified")
    order={"base":0,"tuned":1,"candidate":2}
    return min(eligible,key=lambda r:(-r["correct"],r["model"]!="base",r["mode"]!="original",order[r["model"]]))


def report(folder):
    ratings=json.loads((folder/"review.json").read_text())
    result=[]
    for model in WEIGHTS:
        records=load(folder,model)
        record=ratings.pop(model)
        if record["sha256"]!=hash_file(folder/(model+".csv")):
            raise ValueError("Stale assessment")
        for mode in ("original","reference"):
            subset=[r for r in records if r["mode"]==mode]
            bad={int(n):reason for n,reason in record[mode].items()}
            if not all(1<=n<=len(subset) and why for n,why in bad.items()):
                raise ValueError("Missing reason or unidentified answer")
            if any(item["finish"]!="stop" and n not in bad for n,item in enumerate(subset,1)):
                raise ValueError("All truncated answers must be flagged")
            result.append(dict(model=model,mode=mode,correct=len(subset)-len(bad),total=len(subset),
                               median_token_ms=round(median(float(r["first_token_ms"]) for r in subset),2),
                               median_phrase_ms=round(median(float(r["first_phrase_ms"]) for r in subset),2)))
    if ratings:
        raise ValueError("Unknown model in review")
    selected=rank(result)
    return dict(results=result,follow_up=selected,improvement=selected["correct"]-result[0]["correct"])


def publish(folder, dest=DEST):
    summary=report(folder)
    dest.mkdir(exist_ok=True,parents=True)
    for name in WEIGHTS:
        for ext in [".csv",".json"]:
            shutil.copyfile(folder/(name+ext),dest/(name+ext))
    shutil.copyfile(folder/"review.json",dest/"review.json")
    (dest/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory",type=Path)
    publish(cli.parse_args().directory)
