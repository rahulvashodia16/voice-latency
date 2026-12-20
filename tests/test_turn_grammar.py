"""The optional grammatical rule never checks for a particular word or topic."""

import csv
import io
import json
from collections import Counter
from types import SimpleNamespace

import numpy as np
import pytest

from bench.device_results import CALLERS, DEST, sha
from workers import grammar
from workers.recognize import recognize


def test_syntax_development_set():
    with (DEST/"grammar.csv").open() as f:
        rows=list(csv.DictReader(f))
    assert Counter(row["kind"] for row in rows)=={"command":18,"statement":12,"fragment":10}
    for r in rows:
        assert str(grammar.looks_direct(r["tags"].split()))==r["direct"]
    assert Counter(r["kind"] for r in rows if r["direct"]=="True")=={"command":16}


@pytest.mark.parametrize("tags,expected",[
    ([],False),
    (["Verb","Pronoun"],False),
    (["Verb","Determiner","Noun"],True),
    (["Interjection","Verb","Adjective","Noun"],True),
    (["Adverb","Verb","Preposition","Noun"],True),
    (["Verb","Pronoun","Verb","Adverb"],False),
    (["Pronoun","Verb","Determiner","Noun"],False),
])
def test_initial_word_classes(tags,expected):
    assert grammar.looks_direct(tags) is expected


@pytest.mark.parametrize("text,is_direct,expected,checks",[
    ("Make some tea.",True,256,1),
    ("The water is ready.",False,576,1),
    ("Make some tea",True,576,0),
    ("Why does it whistle?",False,256,0),
])
def test_check_does_not_advance_silence_or_delay_questions(text,is_direct,expected,checks):
    tone=np.full(512,9000,dtype="<i2").tobytes()
    audio=io.BytesIO(tone*8+bytes(1024)*20)
    vad=SimpleNamespace(voice_confidence=lambda x:float(x==tone))
    tagged=[]
    def detect(value):
        tagged.append(value)
        return is_direct
    events=[(kind,value,(audio.tell()//1024-8)*32)for kind,value in recognize(
        audio,None,vad,None,248,decoder=lambda *_:text,direct=detect)]
    assert events[-1]==("end",text,expected)
    assert tagged==[text]*checks
    assert sum(kind=="syntax"for kind,_,_ in events)==checks


def test_revised_hypothesis_does_not_inherit_earlier_direct_flag():
    tone=np.full(512,9000,dtype="<i2").tobytes()
    audio=io.BytesIO(tone*7+bytes(1024)*5+tone*7+bytes(1024)*20)
    vad=SimpleNamespace(voice_confidence=lambda x:float(x==tone))
    utterances=iter(["Open the window.", "My neighbour opened the window."])
    checks=iter([True,False])
    events=[(kind,value,(audio.tell()//1024-19)*32)for kind,value in recognize(
        audio,None,vad,None,248,decoder=lambda *_:next(utterances),direct=lambda text:next(checks))]
    assert [v for k,v,n in events if k=="syntax"] == [True,False]
    assert [e for e in events if e[0]=="end"]==[("end","My neighbour opened the window.",576)]


@pytest.mark.skipif(not grammar.available(),reason="optional macOS tagger")
def test_native_tagger_only_receives_one_line_at_a_time():
    with grammar.DirectRequest() as detector:
        assert detector.tag("Make\nme a sandwich.")==detector.tag("Make me a sandwich.")
        assert detector.tag("I am at home.")
        child=detector.child
        child.kill()
        child.wait()
        assert detector("Help me now.") is False
        assert detector("Another one.") is False
    assert detector.child is None


def test_request_ids_disjoint_and_endpoints_fixed():
    original=json.loads((CALLERS/"public/input.json").read_text())["turns"]
    selected=CALLERS/"requests/input.json"
    assert sha(selected)=="947dbebb79af70a778b4cb20809165ef517209ed954ee166ebc90c6adfc6b9fa"
    fresh=json.loads(selected.read_text())["turns"]
    assert Counter(t["kind"] for t in fresh)=={"question":12,"request":12}
    for key in ("index","sample_id"):
        assert len({r[key] for r in original+fresh})==55
    assert all(not t["text"].rstrip().endswith("?") for t in fresh)
