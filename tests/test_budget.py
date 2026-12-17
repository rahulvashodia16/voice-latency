import sqlite3

import pytest

from control.budget import LIMITS, Budget


def test_budget_persists_even_when_a_call_fails(tmp_path):
    path = tmp_path / "meter.db"
    b = Budget(path)
    b.reserve("attempt1", "livekit")
    b.close()
    b = Budget(path)
    assert b.total() == dict(deepgram=2, elevenlabs=4, openai=2)
    with pytest.raises(sqlite3.IntegrityError):
        b.reserve("attempt1", "livekit")
    b.reserve("attempt2", "livekit_realtime")
    assert b.total() == dict(deepgram=2, elevenlabs=4, openai=27)
    b.close()


def test_strict_limit_and_independent_services(tmp_path, monkeypatch):
    b = Budget(tmp_path / "meter.db")
    monkeypatch.setitem(LIMITS, "elevenlabs", 8)
    b.reserve("a", "pipecat")
    with pytest.raises(RuntimeError, match="elevenlabs"):
        b.reserve("b", "livekit")
    b.reserve("c", "livekit_realtime")
    assert b.total()["elevenlabs"] == 4
    b.close()
