import sqlite3

import pytest

from control.budget import CLOUD_LIMITS, LIMITS, Budget, CloudMeter


def test_incremental_cap_survives_restart_and_includes_failed_speculation(tmp_path):
    path = tmp_path / "caps.sqlite"
    a = CloudMeter(path)
    b = CloudMeter(path)
    for name, cents in CLOUD_LIMITS.items():
        a.reserve(name, cents * 10000 - 1, "canceled")
        with pytest.raises(RuntimeError, match=name):
            b.reserve(name, 1, "retry")
    with pytest.raises(ValueError):
        a.reserve("openai", -1, "refund")
    a.close()
    b.close()
    again = CloudMeter(path)
    assert again.total() == {k: v * 10000 - 1 for k, v in CLOUD_LIMITS.items()}
    again.close()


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


def test_study_ceilings_and_settlement_survive_existing_ledger(tmp_path):
    path = tmp_path / "old.sqlite"
    expected = dict(deepgram=50_000_000, elevenlabs=50_000_000, openai=70_000_000)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE fees (provider TEXT, micros INTEGER, detail TEXT, stamp REAL)")
        db.executemany(
            "INSERT INTO fees VALUES (?, ?, 'prior', 0)",
            [(name, amount - 20) for name, amount in expected.items()],
        )
    meter = CloudMeter(path)
    try:
        assert {k: v * 10_000 for k, v in CLOUD_LIMITS.items()} == expected
        assert meter.total() == {k: v - 20 for k, v in expected.items()}
        ids = {}
        for provider in expected:
            with pytest.raises(RuntimeError, match=provider):
                meter.reserve(provider, 20, "exact cap")
            ids[provider] = meter.reserve(provider, 19, "pending")
        meter.settle_openai(ids["elevenlabs"], 19, 1)
        meter.settle_openai(ids["openai"], 18, 1)
        assert meter.total() == {k: v - 1 for k, v in expected.items()}
        meter.settle_openai(ids["openai"], 19, 9)
        with pytest.raises(RuntimeError, match="openai"):
            meter.reserve("openai", 11, "excess")
        meter.reserve("openai", 10, "next")
        for provider in expected:
            with pytest.raises(RuntimeError, match=provider):
                meter.reserve(provider, 1, "no room")
        assert meter.total() == {k: v - 1 for k, v in expected.items()}
    finally:
        meter.close()
