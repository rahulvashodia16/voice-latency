"""Compare two instruction sets on unrelated conversations. No reference answers reach inference."""

import argparse
import asyncio
import csv
import hashlib
import json
import time
from pathlib import Path

import aiohttp

from control.rooms import CONVERSATION_ADAPTER, Lab, terminate
from workers.common import LOCAL_DELIVERY, instructions
from workers.guidance import guide
from workers.local import Phrases

CASES=Path(__file__).with_name("cases.txt")


def conversations():
    for block in CASES.read_text().strip().split("\n\n"):
        header,*pairs=block.splitlines()
        topic,notes=header.split("|")
        yield topic,notes,[line.split("|") for line in pairs]


async def complete(http,host,messages):
    out=""
    token=phrase=None
    p=Phrases()
    clock=time.perf_counter()
    body=dict(model=host.local_model,messages=messages,temperature=0,stream=True,max_tokens=160)
    done=None
    async with http.post("chat/completions",json=body) as response:
        response.raise_for_status()
        async for line in response.content:
            if not line.startswith(b"data: {"):
                continue
            choices=json.loads(line[6:]).get("choices",[])
            if not choices:
                continue
            item=choices[0]
            bit=item["delta"].get("content")
            if bit:
                elapsed=round(1000*(time.perf_counter()-clock),1)
                if token is None:
                    token=elapsed
                if phrase is None and next(p.feed(bit),None):
                    phrase=elapsed
                out+=bit
            done=item.get("finish_reason") or done
    if not out or done not in {"stop","length"}:
        raise RuntimeError("Incomplete inference")
    return dict(answer=out.strip(),first_token_ms=token,first_phrase_ms=phrase or elapsed,finish=done)


async def run(folder,model,adapter):
    file=folder/(model+".csv")
    with file.open("x",newline="") as stream:
        writer=None
        for mode in ("original","reference"):
            host=Lab(local=True,interactive=True,large=model=="large")
            host.adapter=adapter
            print(model,mode,flush=True)
            try:
                access=await host._start_model("")
                async with aiohttp.ClientSession(
                    base_url=access["base_url"]+"/", headers={"Authorization":"Bearer "+access["api_key"]},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as http:
                    for topic,notes,pairs in conversations():
                        prompt=guide(notes) if mode=="reference" else instructions("local",notes)+LOCAL_DELIVERY
                        messages=[dict(role="system",content=prompt)]
                        async with http.post("chat/completions",json=dict(model=host.local_model,
                            messages=messages+[dict(role="user",content="")],max_tokens=1)) as r:
                            r.raise_for_status()
                            await r.read()
                        for i,(question,criterion) in enumerate(pairs,1):
                            messages.append(dict(role="user",content=question))
                            result=await complete(http,host,messages)
                            messages.append(dict(role="assistant",content=result["answer"]))
                            row=dict(model=model,mode=mode,topic=topic,turn=i,question=question,
                                      criterion=criterion,**result)
                            if writer is None:
                                writer=csv.DictWriter(stream,fieldnames=list(row),lineterminator="\n")
                                writer.writeheader()
                            writer.writerow(row)
                            stream.flush()
                        print(topic,flush=True)
            finally:
                await terminate(host.model)
                host.budget.close()
    metadata=dict(model=model,adapter_sha256=hashlib.sha256(adapter.read_bytes()).hexdigest() if adapter else None,
        cases_sha256=hashlib.sha256(CASES.read_bytes()).hexdigest(),sha256=hashlib.sha256(file.read_bytes()).hexdigest())
    file.with_suffix(".json").write_text(json.dumps(metadata,indent=2)+"\n")


async def main(args):
    args.folder.mkdir(exist_ok=True,parents=True)
    for name in args.model:
        if name=="candidate" and not args.adapter:
            raise ValueError("Specify the additional candidate adapter.")
        await run(args.folder,name,{"tuned":CONVERSATION_ADAPTER,"candidate":args.adapter}.get(name))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    p.add_argument("--model",nargs="+",choices=["base","tuned","large","candidate"],default=["base","tuned"])
    p.add_argument("--adapter",type=Path)
    asyncio.run(main(p.parse_args()))
