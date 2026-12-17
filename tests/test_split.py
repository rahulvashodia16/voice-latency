import numpy as np
from bench.scoring import analyze


def test_discarded_speculation_does_not_count_as_two_audible_answers():
    events=[dict(event="final",text="Tuesday"),dict(event="generated",text="Tuesday is full."),
            dict(event="final",text="Actually Thursday at three"),
            dict(event="answer",text="Thursday at three is free. Shall I book it?")]
    buf=np.zeros((16000,2),np.int16)
    buf[6000:11000,1]=5000
    result=analyze(dict(rate=16000,inputEnd=4000),buf,events,dict(goal="slot"))
    assert result["split"] and not result["duplicate"] and result["passed"]


def test_recovery_uses_corrected_goal_and_real_audio():
    events=[dict(event="answer",text="Five PM."),dict(event="answer",text="Nine AM.")]
    pcm=np.zeros((32000,2),np.int16)
    pcm[6000:14000,1]=5000
    pcm[22000:30000,1]=5000
    args=[dict(rate=16000,inputEnd=4000,interruptAt=10800),pcm,events,{"goal":"five"},{"end":8000,"goal":"nine"}]
    result=analyze(*args)
    assert result["stop_ms"]==200 and result["recovery_ms"]==200
    assert result["recovered"] and not result["passed"]
    pcm[22000:,1]=0
    assert not analyze(*args)["recovered"]
