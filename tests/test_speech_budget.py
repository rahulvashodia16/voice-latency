import pytest

from control.budget import LIMITS, Budget
from workers.common import Trace


def test_short_calls_never_discard_previous_reservations(tmp_path, monkeypatch):
    monkeypatch.setitem(LIMITS, "elevenlabs", 7)
    b = Budget(tmp_path / "cost.db")
    peer = Budget(tmp_path / "cost.db")
    try:
        b.reserve("old", "livekit")
        assert b.remaining_speech() == 120
        assert b.reserve("new", "metered") == dict(deepgram=2, elevenlabs=0, openai=2)
        b.speech(1)
        assert peer.total()["elevenlabs"] == 5
        peer.speech(59)
        assert b.remaining_speech() == 60
        with pytest.raises(ValueError):
            b.speech(-1)
        with pytest.raises(RuntimeError, match="elevenlabs"):
            peer.speech(61)
        b.speech(53)
        assert b.remaining_speech() == 7
        peer.speech(7)
        assert b.remaining_speech() == 0
        for fn in [lambda: b.speech(1), lambda: peer.reserve("next", "metered")]:
            with pytest.raises(RuntimeError, match="elevenlabs"):
                fn()
        assert peer.total() == dict(deepgram=4, elevenlabs=6, openai=4)
    finally:
        b.close()
        peer.close()


def test_worker_charges_the_wire_including_spaces_and_retries(tmp_path, monkeypatch):
    monkeypatch.setitem(LIMITS, "elevenlabs", 2)
    t = Trace()
    t.charge_speech("Unmetered")
    t.budget = Budget(tmp_path / "ledger.sqlite")
    try:
        for packet in [" ", "hello ", "hello ", ""]:
            t.charge_speech(packet)
        assert t.budget.remaining_speech() == 47
        with pytest.raises(RuntimeError, match="elevenlabs"):
            t.charge_speech("a" * 48)
        assert t.budget.remaining_speech() == 47
    finally:
        t.budget.close()
