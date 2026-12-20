"""Recheck the reference-following study without audio hardware, providers or a GPU."""

import json
import re
from collections import Counter, defaultdict

import pytest

from bench.grounding.data import examples
from bench.grounding.results import DEST, rank, report
from bench.grounding.study import conversations
from control.rooms import ROOT
from workers.guidance import guide


def normalize(text):
    return re.sub("[^a-z0-9]", "", text.lower())


def test_no_caller_or_development_question_is_used_for_reference_training(tmp_path):
    from bench.grounding.data import prepare

    earlier=defaultdict(list)
    split_stats=Counter()
    prompts=set()
    for split,name,history in examples():
        assert history[0]["role"]=="system"
        assert history[-2]["role"]=="user" and history[-1]["role"]=="assistant"
        previous=earlier[split,name]
        if previous:
            assert history[:-2]==previous
        earlier[split,name]=history
        prompts.add(normalize(history[-2]["content"]))
        split_stats[split]+=1
    assert split_stats=={"train":276,"valid":52}
    assert len({name for _,name in earlier})==len(earlier)
    for file in (ROOT/"bench/callers").glob("*/input.json"):
        for item in json.loads(file.read_text())["turns"]:
            assert normalize(item["text"]) not in prompts
    topics=set()
    for name,notes,pairs in conversations():
        topics.add(name)
        assert len(pairs)==5
        for question,criterion in pairs:
            assert normalize(question) not in prompts
            assert criterion and criterion not in guide(notes)
    assert len(topics)==8
    for file in (ROOT/"results/on-device/guests").glob("*.json"):
        for t in json.loads(file.read_text())["turns"]:
            assert normalize(t["question"]) not in prompts
    out=tmp_path/"data"
    prepare(out)
    for split,count in split_stats.items():
        lines=(out/f"{split}.jsonl").read_text().splitlines()
        assert len(lines)==count
        assert [json.loads(x)["messages"] for x in lines]==[h for s,_,h in examples() if s==split]


def test_reference_guide_keeps_user_notes_local_to_a_single_call():
    marker="The river path closes after the last ferry."
    assert guide(marker).count(marker)==1
    assert marker not in guide("")
    assert "Reference for this call" not in guide("   ")
    for path in (ROOT/"bench/callers").glob("*/input.json"):
        for item in json.loads(path.read_text())["turns"]:
            assert item["text"] not in guide(marker)


def test_fast_variant_rule_and_tie_breakers():
    def variant(model,mode,count,ms):
        return dict(model=model,mode=mode,correct=count,median_phrase_ms=ms)

    slow=variant("candidate","reference",40,200)
    fast=variant("base","original",31,130)
    alternative=variant("tuned","original",32,140)
    test=variant("base","reference",32,110)
    bigger=variant("large","reference",40,140)
    assert rank([bigger,slow,fast,alternative])==alternative
    assert rank([alternative,test])==test
    assert rank([test,{**fast,"correct":32}])["mode"]=="original"
    with pytest.raises(ValueError,match="qualified"):
        rank([bigger,slow])


def test_reference_study_report():
    selected=json.loads((DEST/"summary.json").read_text())
    assert report(DEST)==selected
    assert all(row["total"]==40 for row in selected["results"])
    assert len(selected["results"])==8
    scores=json.loads((ROOT/"bench/grounding/validation.json").read_text())
    assert scores["selected"]==min(scores["scores"],key=scores["scores"].get)
    assert len(scores["scores"])==6
