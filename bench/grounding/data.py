"""Combine the two earlier independent training sets with new reference-following examples."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from workers.guidance import guide

FOLDER=Path(__file__).parent
ADAPTER=FOLDER.parent/"adapter"


def examples():
    with (ADAPTER/"examples.psv").open() as stream:
        for i,r in enumerate(csv.DictReader(stream,delimiter="|"),1):
            yield r["split"],f"single-{i}",[
                dict(role="system",content=guide(r["background"])),
                dict(role="user",content=r["caller"]),
                dict(role="assistant",content=r["assistant"]),
            ]
    seen=set()
    for file,count in ((ADAPTER/"dialogues.txt",6),(FOLDER/"extra.txt",5)):
        for block in file.read_text().strip().split("\n\n"):
            header,*turns=block.splitlines()
            split,topic,notes=header.split("|")
            if split not in {"train","valid"} or topic in seen or len(turns)!=count:
                raise ValueError(f"Unexpected dialogue {topic}")
            seen.add(topic)
            messages=[dict(role="system",content=guide(notes))]
            for pair in turns:
                caller,response=pair.split("|")
                messages.append(dict(role="user",content=caller))
                messages.append(dict(role="assistant",content=response))
                yield split,topic,messages.copy()


def prepare(out):
    data=list(examples())
    if Counter(s for s,_,_ in data)!={"train":276,"valid":52}:
        raise ValueError("Wrong split counts")
    out.mkdir(parents=True,exist_ok=False)
    for split in ("train","valid"):
        rows=[json.dumps(dict(messages=m)) for s,_,m in data if s==split]
        (out/(split+".jsonl")).write_text("\n".join(rows)+"\n")
        print(split,len(rows))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path)
    prepare(parser.parse_args().out)
