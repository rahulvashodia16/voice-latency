"""No network. Speech control never gives a caller reply credit."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from workers.spoken_controls import Controls, control
from workers.turn_policy import Floor


@pytest.mark.parametrize(
    "text", ["Pause.", "Stop!", "Wait a second.", "Please hold on.", "Let me finish!", "Be quiet."]
)
def test_direct_playback_control(text):
    assert control(text)
    assert control(text, answering=True)


@pytest.mark.parametrize(
    "text",
    [
        "Stop?",
        "Do we stop here?",
        "No, the first one.",
        "Wait, did you say ten?",
        "A bus stop.",
        "Cancel the reservation.",
        "One minute costs what?",
        "No more than ten.",
        " ",
        "Stop by the library.",
    ],
)
def test_questions_and_actions_are_not_standalone_controls(text):
    assert not control(text)


def test_direct_answer_to_a_question_survives():
    assert control("No.") and not control("No.", answering=True)


def test_veto_always_leaves_room_for_a_correction():
    gate = Controls(None)
    assert not gate.veto("Whale")
    gate.detected = True
    assert gate.veto("Whale.")
    for query in ["What?", "Whale watching.", "No I meant fourteen."]:
        assert not gate.veto(query)


@pytest.mark.asyncio
async def test_command_only_armed_for_real_speech_during_output():
    gate = Controls(None, lambda *a: True)
    mic = Floor()
    for _t in range(30):
        for _ in range(2):
            mic.push([0] * 160, active=False)
        gate.feed(bytes(640), mic, True, "playing", MagicMock())
    assert gate.onset < 0 and not gate.task
    for _ in range(2):
        mic.push([900, -900] * 80, active=False)
    gate.feed(bytes(640), mic, False, None, MagicMock())
    assert gate.onset < 0 and not gate.task


@pytest.mark.asyncio
async def test_only_one_bounded_snapshot_and_no_result_in_a_new_turn():
    reader = MagicMock(return_value=True)
    gate = Controls(None, reader)
    floor = SimpleNamespace(total=0, quiet=0, last_restart=0)
    for i in range(20, 621, 20):
        floor.total = i
        floor.quiet = max(i - 440, 0)
        gate.feed(bytes(640), floor, True, "old", MagicMock())
    assert gate.task and gate.pending(floor)
    await gate.task
    floor.last_restart = floor.total = 640
    floor.quiet = 0
    gate.feed(bytes(640), floor, False, None, MagicMock())
    assert not gate.detected and not gate.veto("Interruption.")
    assert reader.call_count == 1
    assert len(reader.call_args[0][1]) == 620 * 32
    await gate.close()


@pytest.mark.asyncio
async def test_long_talk_cannot_fire_or_accumulate_unbounded_pcm():
    gate = Controls(None, lambda *a: True)
    floor = SimpleNamespace(total=0, quiet=0, last_restart=0)
    for i in range(20, 8200, 20):
        floor.total = i
        gate.feed(bytes(640), floor, True, "old", MagicMock())
    assert gate.onset < 0 and gate.pcm is None and gate.task is None
    assert len(gate.tail) == 12
    await gate.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [True, False, OSError("no model")])
async def test_control_result_requires_matching_generation_and_onset(result):
    reader = MagicMock(return_value=result if isinstance(result, bool) else None)
    if isinstance(result, Exception):
        reader.side_effect = result
    gate = Controls(None, reader)
    progress = SimpleNamespace(last_restart=0)
    trace = MagicMock()
    for now in range(20, 621, 20):
        progress.total = now
        progress.quiet = max(0, now - 420)
        gate.feed(bytes(640), progress, True, "old", trace)
        if gate.task:
            try:
                await gate.task
            except OSError:
                pass
    assert gate.generation == "old"
    assert gate.detected is (result is True)
    assert gate.veto("Waves.") is (result is True)
    assert not gate.pending(progress) and reader.call_count == 1
    if isinstance(result, Exception):
        trace.log.assert_any_call("control_unavailable", kind="OSError")
    progress.total = progress.last_restart = 640
    progress.quiet = 0
    gate.feed(bytes(640), progress, True, "new", trace)
    assert gate.generation == "new" and not gate.detected
    assert gate.pending(progress)
    await gate.close()
