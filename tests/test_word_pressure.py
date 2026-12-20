from bench.draft_pacing import Offer, replay
from bench.word_lead import Example, schedule
from bench.word_pressure import Proposals, simulate
from workers.turn_policy import Planner


def job(events=None):
    if events is None:
        events = [
            Offer(-600, "local", "Where is the?"),
            Offer(-90, "primary", "Where is the courtyard?", confidence=0.8, segment=4),
            Offer(200, "end", "Where is the courtyard?"),
        ]
    row = Example("trial", "run", "label", 1, "", events, "Where is the courtyard")
    return row, {k: dict(elapsed=45, delta=" courtyard?") for k in schedule([row])}


def test_prediction_does_not_observe_or_select():
    row, responses = job()
    updates = Proposals(row.notes, responses, 1, 1)
    estimate = replay(updates.events(row.stream), Planner, 8, 550, private=updates)
    assert estimate.source == "prediction" and estimate.at == -555 and estimate.starts == 1
    assert (updates.admitted, updates.rejected) == (1, 0)
    row.stream[-1] = Offer(10, "end", "Where is the exit?")
    trial = simulate(row, responses, 550, 1, 1)
    assert trial["predicted"] == 1 and trial["used"] == 0 and trial["gain_ms"] == 0
    # The obsolete guess was independently heard at -90 ms, so both
    # spend two starts. It cannot satisfy the later different selection.
    assert trial["starts"] == trial["baseline_starts"] == 2
    row.stream.pop(1)
    trial = simulate(row, responses, 550, 1, 1)
    assert trial["starts"] == trial["baseline_starts"] + 1


def test_cancel_before_a_new_reading_and_during_resume():
    for e in (Offer(-570, "local", "Where is it?"), Offer(-570, "resume", "")):
        row, responses = job()
        row.stream.insert(1, e)
        data = simulate(row, responses, 350, 1, 1)
        assert data["used"] == 0 and data["gain_ms"] == 0
        # The newer reading may fund its own, different guess.
        assert data["estimate_ms"] == -90


def test_duplicate_does_not_restart_or_add_work():
    row, responses = job()
    row.stream.insert(1, row.stream[0]._replace(at=-575))
    row.stream.insert(3, row.stream[0]._replace(at=-55))
    updates = Proposals(row.notes, responses, 2, 0)
    result = replay(updates.events(row.stream), Planner, 8, 550, private=updates)
    assert result.at == -555 and result.starts == 1
    assert updates.admitted == 1


def test_no_extra_slots_or_overrun():
    row, responses = job()
    trial = simulate(row, responses, 350, 1, 4)
    assert trial["predicted"] == 0 and trial["rejected"] >= 1 and trial["used"] == 0
    updates = Proposals(row.notes, responses, 1, 0)
    result = replay(updates.events(row.stream), Planner, 2, 350, private=updates)
    assert updates.admitted == 0 and result.at == -90


def test_previous_segment_cannot_win():
    row, _ = job()
    row.stream[1:1] = [
        Offer(-400, "end", "Where is the courtyard?"),
        Offer(-350, "split", "Where is the courtyard?"),
    ]
    row, responses = job(row.stream)
    trial = simulate(row, responses, 550, 1, 0)
    assert trial["used"] == 0 and trial["predicted"] == 1 and trial["gain_ms"] == 0


def test_does_not_consult_the_expected_text():
    row, responses = job()
    before = simulate(row, responses, 550, 1, 1)
    row.target = "Hint not available at runtime"
    assert before == simulate(row, responses, 550, 1, 1)


def test_record_never_joins_two_turns():
    row, _ = job()
    row.stream.insert(0, Offer(-680, "end", "Earlier message?"))
    row, responses = job(row.stream)
    assert simulate(row, responses, 550, 1, 1)["predicted"] == 0
