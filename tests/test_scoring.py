import numpy as np
import pytest
from bench.scoring import speech_regions, on_time, analyze, stages, answer_ok


@pytest.mark.parametrize("start,length",[(0,0),(1250,1),(8000,60)])
def test_noise_and_click(start,length):
    data=np.random.default_rng(2026).normal(0,.0005,16000)
    data[start:start+length]=.9
    assert speech_regions(data,16000)==[]


@pytest.mark.parametrize("gap",[-100,0,100,450,499,500,501,750])
def test_early_and_strict_threshold(gap):
    sr=48000
    pcm=np.zeros((sr*2,2),dtype=np.int16)
    onset=sr+48*gap
    pcm[onset:onset+6000,1]=230
    score=analyze(dict(rate=sr,inputEnd=sr),pcm,[{"event":"answer","text":"Five PM."}],{"goal":"five"})
    assert score["first_content_ms"]==gap
    assert score["passed"]==(0<=gap<500)


def test_missing_and_incorrect_are_failures():
    pcm=np.zeros((16000,2),dtype=np.int16)
    meta=dict(inputEnd=5000,rate=16000)
    goal=dict(goal="nine")
    assert not on_time(None,True)
    assert analyze(meta,pcm,[],goal)["status"]=="silent"
    pcm[6500:9000,1]=5000
    assert not analyze(meta,pcm,[dict(event="answer",text="Five PM.")],goal)["passed"]
    assert not analyze(meta,pcm,[dict(event="answer",text="Um, nine AM.")],goal)["passed"]
    assert not analyze(meta,pcm,[dict(event="answer",text="Nine AM.")]*2,goal)["passed"]


@pytest.mark.parametrize("goal,text,valid",[
    ("five","We close at five PM.",True),("five","We open at five AM.",False),
    ("confirm","Thursday at three is confirmed.",True),("slot","Wednesday at three.",False),
    ("slot","Thursday at three isn't available?",False),("clarify","What day do you mean?",True),
    ("clarify","Thursday at three works.",False),("hours","Nine AM to five PM.",True),
    ("slot","Thursday at three PM is available. Shall I book it?",True),
    ("slot","Thursday at three isn't available.",False),("slot","Thursday at three?",False),
    ("confirm","Thursday at three is available. Confirm?",False),
    ("five","We close at five a.m.",False),("hours","Nine PM to five AM",False)
])
def test_facts(goal,text,valid):
    assert answer_ok(goal,text) is valid


def test_measure_speculation_as_signed_time():
    e=[dict(event=k,ns=n*1000000) for k,n in
        [("proposal",300),("llm_request",310),("provider_end",500),("first_token",600)]]
    assert stages(e)["proposal_lead_ms"]==200
    assert stages(e)["request_vs_end_ms"]==-190
    assert stages(e)["model_ms"]==290
