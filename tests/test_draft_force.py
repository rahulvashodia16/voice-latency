"""Guard studies use the recognition state preceding the manual request."""

from bench.draft_force import decisions


def seq(names):
    return [dict(event=event, ns=i * 1000000, **row) for i, (event, row) in enumerate(names)]


UPDATE = "proposal", {"text": "When can we start?", "scores": [0.9] * 4}
TOKEN = "draft_token", {"text": "When can we start"}
ASK = "manual_end_requested", {"covered_ms": 200, "last_sound_ms": 140}
END = "flux_trigger", {"trigger": "manual"}


def test_later_work_never_counts_as_ready():
    (row,) = decisions(seq([UPDATE, ASK, TOKEN, END, ("confirmed", {})]))
    assert not row["token"]
    assert row["uncertain"]
    assert row["manual"]
    assert row["status"] == "confirmed"


def test_corrected_word_not_an_equal_key():
    (row,) = decisions(seq([UPDATE, TOKEN, ("raw_interim", {"text": "When can we stop?"}), ASK, END]))
    assert not row["token"]
    assert row["status"] == "unconfirmed"


def test_reuse_limited_to_current_segment():
    observations = seq(
        [
            UPDATE,
            TOKEN,
            ASK,
            END,
            ("selection", {"text": "When can we start?"}),
            ("continuation", {}),
            UPDATE,
            ASK,
            END,
            ("confirmed", {}),
        ]
    )
    a, b = decisions(observations)
    assert a["token"] and not b["token"]
    assert a["status"] == "continuation"


def test_manual_request_can_race_a_natural_end():
    (row,) = decisions(
        seq([UPDATE, TOKEN, ASK, ("flux_trigger", {"trigger": "model"}), ("confirmed", {})])
    )
    assert not row["manual"]
    assert row["token"]


def test_exclude_unguarded_older_rows():
    (row,) = decisions(seq([UPDATE, TOKEN, ("manual_end_requested", {}), END]))
    assert not row["observed"]
    assert row["uncertain"] is None
