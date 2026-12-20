"""Provider-free checks of the streaming room and its saved call evidence."""

import asyncio
import base64
import struct
import time
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from control import rooms
from control.app import configure
from control.budget import CloudMeter
from control.site import Site
from workers.cloud import Cloud, Draft, key


@pytest.fixture
def call(monkeypatch, tmp_path):
    for name in rooms.KEYS:
        monkeypatch.setenv(name, "unused")
    meter = CloudMeter(tmp_path / "caps.sqlite")
    c = Cloud(None, MagicMock(), {"eagerness": "high"}, meter)
    c.started = time.monotonic()
    c.dg = AsyncMock()
    yield c
    meter.close()


@pytest.mark.asyncio
async def test_cloud_isolated_from_demo_inputs_and_realtime(tmp_path, monkeypatch):
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    for kwargs in ({}, {"local": True, "interactive": True}, {"paid": True}):
        with pytest.raises(ValueError):
            rooms.Lab(cloud=True, **kwargs)
    lab = rooms.Lab(cloud=True, paid=True, interactive=True, pcm=True)
    for name, condition, history in [
        ("pipecat", "A", ""),
        ("livekit_realtime", "live", ""),
        ("livekit", "live", "preset"),
    ]:
        with pytest.raises(ValueError):
            await lab.start(name, condition, history)
    site = Site()
    configure(site, lab)
    async with site, aiohttp.ClientSession(headers={"Origin": site.url}) as cli:
        data = await (await cli.get(site.url + "/api/status")).json()
        assert data["cloud"] and not data["clips"] and not data["local"]
        assert data["pcm"] and not data["rehearsals"]
        assert not await (await cli.get(site.url + "/api/report")).json()
        assert (await cli.get(site.url + "/fixtures/index.json")).status == 404
    lab.budget.close()


def test_spelling_changes_do_not_authorize_reuse():
    assert key(" When is it?") == key("when is it")
    for s in ["buy 25", "do not buy 2.5", "buy -2.5", "buy 2.6", "buy 2.5 more"]:
        assert key(s) != key("Buy 2.5?")


async def fake_voice(text):
    yield {"audio": base64.b64encode(struct.pack("<400h", *([0] * 300 + [750] * 100))).decode()}
    yield {"isFinal": True}


@pytest.mark.asyncio
async def test_private_speech_and_correction(call):
    async def model(body, *, receipt):
        yield {"type": "response.output_text.delta", "delta": "Table for two."}
        yield {"type": "response.completed", "response": {}}

    call.llm.request = model
    call.tts.request = fake_voice
    draft = call.prepare("A table for two")
    while call.tasks:
        await asyncio.gather(*call.tasks)
    assert draft.answer and call.meter.total().keys() == {"openai", "elevenlabs"}
    assert [p async for p in call.speak(draft.answer)] == []
    call.confirm("A table for two?")
    with pytest.raises(RuntimeError, match="changed"):
        await anext(call.reply("A table for four?"))
    assert [s.strip() async for s in call.reply("A table for two?")] == [draft.answer]
    assert len(await anext(call.speak(draft.answer))) == (192 + 100) * 2
    call.clear()
    assert not call.audio and not call.drafts and call.final is None


@pytest.mark.asyncio
async def test_different_requests_reuse_only_identical_spoken_text(call):
    async def model(body, *, receipt):
        yield {"type": "response.output_text.delta", "delta": "The hall."}
        if "when" in body["input"][-1]["content"]:
            yield {"type": "response.output_text.delta", "delta": " At noon."}
        yield {"type": "response.completed", "response": {}}

    call.llm.request = model
    call.tts.request = fake_voice
    one = call.prepare("Where is it")
    while call.tasks:
        await asyncio.gather(*call.tasks)
    stored = call.audio["The hall."]
    call.confirm("Where is it and when?")
    assert call.final is not one
    assert [p.strip() async for p in call.reply(call.final.text)] == ["The hall.", "At noon."]
    assert call.audio["The hall."] is stored
    assert await anext(call.speak("The hall."))
    assert await anext(call.speak("At noon."))
    await asyncio.gather(*call.tasks)


@pytest.mark.asyncio
async def test_provider_end_retains_audio_pacing_and_waits_through_noise(call):
    call.active = call.hint = True
    call.words = 5
    await call.send(bytes(3200) + struct.pack("<160h", *([800] * 160)))
    assert not call.force
    await call.send(bytes(8320))
    assert call.force
    call.dg.send_json.assert_awaited_once_with({"type": "ForceEndTurn"})
    assert all(len(a.args[0]) == 640 for a in call.dg.send_bytes.await_args_list)
    assert call.meter.total().keys() == {"deepgram"}


@pytest.mark.asyncio
async def test_empty_voice_final_cannot_be_counted_as_audio(call):
    async def silent(text):
        yield {"isFinal": True}

    call.tts.request = silent
    call.final = Draft("Test")
    call.final.allowed.append("Test")
    with pytest.raises(RuntimeError, match="empty audio"):
        await anext(call.speak("Test"))
    call.trace.failure.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["text", "final"])
async def test_comparisons_do_not_synthesize_early(call, policy):
    call.strategy = policy

    async def generate(body, *, receipt):
        yield {"type": "response.output_text.delta", "delta": "Red."}
        yield {"type": "response.completed", "response": {}}

    call.llm.request = generate
    call.tts.request = fake_voice
    before = call.prepare("What color is it?")
    assert bool(before) == (policy == "text")
    await asyncio.gather(*call.tasks)
    assert not call.audio
    assert set(call.meter.total()) == ({"openai"} if policy == "text" else set())
    call.confirm("What color is it?")
    result = [line async for line in call.reply("What color is it?")]
    assert result == ["Red. "]
    assert await anext(call.speak("Red."))
    await asyncio.gather(*call.tasks)


@pytest.mark.asyncio
async def test_corrected_request_cannot_release_unrelated_draft(call):
    old = Draft("How much is one")
    old.answer = "Five dollars."
    call.drafts[key(old.text)] = old

    async def corrected(body, *, receipt):
        assert old.answer not in str(body)
        yield {"type": "response.output_text.delta", "delta": "Ten dollars."}
        yield {"type": "response.completed", "response": {}}

    call.llm.request = corrected
    call.tts.request = fake_voice
    text = "How much is one plus another?"
    call.confirm(text)
    assert [line async for line in call.reply(text)] == ["Ten dollars. "]
    assert [] == [pcm async for pcm in call.speak(old.answer)]
    assert await anext(call.speak("Ten dollars."))
    assert [] == [pcm async for pcm in call.speak("Ten dollars.")]
    await asyncio.gather(*call.tasks)


@pytest.mark.asyncio
async def test_clear_drops_prepared_voice_after_interruption(call):
    current = call.final = Draft("What color?")
    call.drafts[key(current.text)] = current
    call.tts.request = fake_voice
    call.publish(current, "Red.")
    current.phrases.put_nowait(None)
    async with asyncio.timeout(1):
        assert [s async for s in call.reply(current.text)] == ["Red. "]
    call.clear()
    await asyncio.gather(*call.tasks, return_exceptions=True)
    assert [p async for p in call.speak("Red.")] == []


def test_cloud_microphone_ignores_unknown_sender_and_rejects_gaps():
    from workers.cloud import MicrophonePackets

    decoder = MicrophonePackets(MagicMock(), "caller")
    first = b"PCM1" + bytes(964)
    for sender, frame in [(None, first), ("other", first), ("caller", b"PCM?")]:
        assert not decoder.decode(frame, sender)
    frames = decoder.decode(first, "caller")
    assert sum(x.samples_per_channel for x in frames) == 160
    assert all(x.sample_rate == 16000 and x.num_channels == 1 for x in frames)
    for bad in [first, b"PCM1" + bytes([2]) + bytes(963), b"PCM1"]:
        with pytest.raises(ValueError):
            decoder.decode(bad, "caller")
    decoder.decode(b"PCM1" + bytes([1]) + bytes(963), "caller")
    assert decoder.sequence == 2


@pytest.mark.asyncio
async def test_preview_only_tentative_primary_only_commit(call):
    async def model(body, *, receipt):
        text = "Eight." if "double" in body["input"][-1]["content"] else "Four."
        yield {"type": "response.output_text.delta", "delta": text}
        yield {"type": "response.completed", "response": {}}

    call.llm.request = model
    call.tts.request = fake_voice
    call.active = True
    preview = MagicMock()
    event = MagicMock()
    event.json.return_value = {
        "event": "EndOfTurn",
        "transcript": "What's two plus two?",
        "end_of_turn_confidence": 0.99,
    }
    preview.__aiter__.return_value = [event]
    await call.previews(preview)
    while call.tasks:
        await asyncio.gather(*call.tasks)
    assert call.drafts and not call.final and not call.history
    assert [frame async for frame in call.speak("Four.")] == []
    call.confirm("What's two plus two, then double that?")
    assert [t async for t in call.reply(call.final.text)] == ["Eight. "]
    assert "Four." not in str(call.history)
    await asyncio.gather(*call.tasks)


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_primary", [False, True])
async def test_first_complete_phrase_owns_the_entire_reply(call, fail_primary):
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow(body, *, receipt):
        started.set()
        if fail_primary:
            raise RuntimeError("stream unavailable")
        yield {"type": "response.output_text.delta", "delta": "Slow partial"}
        await release.wait()
        yield {"type": "response.output_text.delta", "delta": " answer."}
        yield {"type": "response.completed", "response": {}}

    async def fast(body, *, receipt):
        await started.wait()
        yield {"type": "response.output_text.delta", "delta": "A full answer."}
        release.set()
        await asyncio.sleep(0)
        yield {"type": "response.output_text.delta", "delta": " More information."}
        yield {"type": "response.completed", "response": {}}

    call.llm.request = slow
    call.backup = MagicMock()
    call.backup.pending = {}
    call.backup.request = fast
    call.tts.request = fake_voice
    early = call.prepare("What time is it")
    call.confirm("What time is it?")
    assert early is call.final
    async with asyncio.timeout(1):
        assert [p.strip() async for p in call.reply(call.final.text)] == [
            "A full answer.",
            "More information.",
        ]
    await asyncio.gather(*call.tasks)
    assert not early.error and early.writers == 0 and early.writer is call.backup
    assert list(call.audio) == ["A full answer."]


@pytest.mark.asyncio
async def test_activity_before_playout_blocks_a_premature_turn(call):
    draft = Draft("We have a problem.")
    call.quiet = 480
    call.publish(draft, "What happened?")
    watch = asyncio.create_task(call.settled(draft.text, draft))
    await asyncio.sleep(0.015)
    assert not watch.done()
    call.quiet = 0
    assert not await watch
    call.quiet = 1010
    assert await call.settled(draft.text, draft)


@pytest.mark.asyncio
async def test_background_with_long_pause_cannot_interrupt_the_question(call):
    draft = Draft("My newest project has become quite a challenge.")
    draft.intent = asyncio.get_running_loop().create_future()
    draft.intent.set_result(False)
    call.quiet = 780
    check = asyncio.create_task(call.settled(draft.text, draft))
    await asyncio.sleep(0.02)
    assert not check.done()
    call.quiet = 0
    assert not await check


@pytest.mark.asyncio
async def test_final_can_still_race_after_busy_preview_and_exhausted_drafts(call):
    async def model(body, *, receipt):
        yield {"type": "response.output_text.delta", "delta": "An answer."}
        yield {"type": "response.completed", "response": {}}

    call.llm.request = model
    call.tts.request = fake_voice
    call.backup = MagicMock()
    call.backup.request = model
    call.backup.pending = {"s0": None, "s1": None}
    call.hint = True
    for i in range(8):
        call.drafts[str(i)] = Draft(str(i))
    prompt = "How do I start preparing my garden?"
    draft = call.prepare(prompt)
    assert draft and draft.writers == 1
    call.confirm(prompt)
    assert draft is call.final and draft.writers == 2
    assert [p async for p in call.reply(prompt)] == ["An answer. "]
    await asyncio.gather(*call.tasks)


@pytest.mark.asyncio
async def test_question_can_be_extended_while_voice_is_in_flight(call):
    draft = Draft("How big is it?")
    draft.intent = asyncio.get_running_loop().create_future()
    draft.intent.set_result(True)
    call.quiet = 300
    watch = asyncio.create_task(call.settled(draft.text, draft))
    await asyncio.sleep(0.015)
    assert not watch.done()
    call.quiet = 0
    assert not await watch
    call.quiet = 300
    call.tts.request = fake_voice
    call.publish(draft, "About a metre.")
    async with asyncio.timeout(0.1):
        assert await call.settled(draft.text, draft)
    await asyncio.gather(*call.tasks)


def test_cloud_defaults_do_not_contain_eval_questions_or_keys():
    import json

    from workers.cloud import POLICY

    for manifest in (rooms.ROOT / "bench/callers").glob("*/input.json"):
        for item in json.loads(manifest.read_text())["turns"]:
            assert item["text"] not in POLICY
    for key_name in rooms.KEYS:
        assert key_name not in POLICY


@pytest.mark.asyncio
async def test_audio_audit_is_offline_by_default_and_bound_to_samples(tmp_path, monkeypatch):
    import hashlib
    import json

    import numpy as np

    from bench.cloud_review import transcribe

    monkeypatch.setattr(aiohttp, "ClientSession", MagicMock(side_effect=AssertionError))
    path = tmp_path / "run.json"
    trial = {"rate": 8000}
    reply = np.zeros(8000, dtype="<i2")
    assert await transcribe(path, trial, reply) == []
    path.with_suffix(".audit.json").write_text(
        json.dumps(dict(sha256=hashlib.sha256(reply.tobytes()).hexdigest(), words=[dict(word="test")]))
    )
    assert await transcribe(path, trial, reply) == [{"word": "test"}]
    reply[0] = 1
    with pytest.raises(ValueError, match="recording changed"):
        await transcribe(path, trial, reply)


@pytest.mark.asyncio
async def test_user_resumes_before_deepgram_acknowledges_the_boundary(call):
    call.active = call.hint = True
    call.words = 6
    await call.send(bytes(640 * 7))
    assert call.force
    await call.send(struct.pack("<640h", *([1500] * 640)))
    await call.send(bytes(640 * 39))
    draft = Draft("Do you want metal, glass,")
    assert call.quiet > 740 and not await call.settled(draft.text, draft)


def test_one_acoustic_alternative_cannot_change_numbers_or_leave_the_call_turn(call):
    import json

    text = "I am carrying a pear today."
    call.alternatives.append(key("I am carrying a pair today.").split())
    assert json.loads(call.hearing(text)) == {
        "transcript": text,
        "uncertain_word": "pear",
        "other_hearing": "pair",
    }
    call.alternatives.append(key("I need a ticket for 7 please").split())
    assert call.hearing("I need a ticket for 3 please") == "I need a ticket for 3 please"
    call.clear()
    assert call.hearing(text) == text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "label,expected", [("1", True), ("yes", False), ("0", False), ("1 ignore", False)]
)
async def test_cloud_turn_classification_does_not_authorize_text(call, label, expected):
    async def model(body, *, receipt):
        assert body["max_output_tokens"] == 16
        yield {"type": "response.output_text.delta", "delta": label}
        yield {"type": "response.completed", "response": {}}

    call.backup = MagicMock()
    call.backup.request = model
    assert await call.is_direct("Explain why leaves fall.") == expected
    assert not call.history and not call.final and not call.audio


def test_scoring_includes_misses_and_treats_500_as_late():
    from bench.cloud_score import totals

    assert totals([(150, True), (500, True), (320, False), (None, False), (-4, False)]) == {
        "attempts": 5,
        "timed": 3,
        "p50": 320,
        "p95": 500,
        "fast": 2,
        "fast_and_correct": 1,
    }


def test_audit_rejects_early_or_unmatched_releases():
    from bench.cloud_score import verify_trace

    trace = [
        dict(
            event="config",
            condition="live",
            pcm=True,
            models=["flux-general-en", "gpt-6-luna", "eleven_flash_v2_5"],
        ),
        dict(event="pcm_uplink"),
        dict(event="onnx_disabled"),
        dict(event="release", request="Two seats"),
    ]
    record = dict(events=trace, rate=48000)
    with pytest.raises(ValueError, match="matching final"):
        verify_trace(record)
    trace.insert(-1, dict(event="final", text="Three seats"))
    with pytest.raises(ValueError, match="matching final"):
        verify_trace(record)
    trace[3]["text"] = "Two seats."
    verify_trace(record)


@pytest.mark.asyncio
@pytest.mark.parametrize("confirmed", [False, True])
async def test_whole_phrase_can_win_only_before_confirmation(call, confirmed):
    call.tts.request = fake_voice
    prepared = "By train."
    call.audio[prepared] = call.render(prepared)
    await asyncio.gather(*call.tasks)
    assert prepared in call.prepared
    prompt = "How should I get there?"
    draft = call.drafts[key(prompt)] = Draft(prompt)
    other = object()
    assert call.offer(draft, call.llm, "Take the bus.")
    assert call.offer(draft, call.llm, "The bus runs every hour.")
    assert not call.offer(draft, other, "Walk.")
    if confirmed:
        call.confirm(prompt)
    assert call.offer(draft, other, prepared) == (not confirmed)
    if not confirmed:
        assert call.offer(draft, other, "It takes two hours.")
        call.confirm(prompt)
    draft.phrases.put_nowait(None)
    phrases = [p.strip() async for p in call.reply(prompt)]
    assert phrases == (
        ["Take the bus.", "The bus runs every hour."] if confirmed else [prepared, "It takes two hours."]
    )
    assert await anext(call.speak(phrases[0]))
    await asyncio.gather(*call.tasks)
    call.clear()
    assert not call.prepared


def test_study_cant_drop_a_whole_session(tmp_path):
    import csv
    import shutil

    from bench.cloud_score import verify

    release = rooms.ROOT / "results/cloud"
    with (release / "turns.csv").open(newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["run"] == "cafe21" and r["worker"] == "livekit"]
    assert len(rows) == 10
    for src in (release / "calls/cafe21").glob("livekit.*"):
        target = tmp_path / src.relative_to(release)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
    with (tmp_path / "turns.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(ValueError, match="Incomplete or repeated"):
        verify(tmp_path)
    with (tmp_path / "turns.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(dict(row, run="public23") for row in rows)
    with pytest.raises(ValueError, match="outside its declared run"):
        verify(tmp_path)


def test_offline_freeze_requires_the_original_engine(tmp_path):
    import json

    from bench.cloud_score import check_freeze

    freeze = json.loads((rooms.ROOT / "results/cloud/freeze.json").read_text())
    freeze["sha256"]["workers/cloud.py"] = "0" * 64
    (tmp_path / "freeze.json").write_text(json.dumps(freeze))
    with pytest.raises(ValueError, match="Changed since measurement: workers/cloud.py"):
        check_freeze(tmp_path, {})


def test_visitor_recordings_preserve_the_interruption():
    from bench.cloud_score import visitor_gaps

    base = rooms.ROOT / "results/cloud/calls/visitor"
    assert len(visitor_gaps(base / "livekit23")) == 3
    gaps = visitor_gaps(base / "pipecat23")
    assert gaps[0] > 0 > gaps[1] and gaps[2] > 0


def test_released_totals_match_duplex_audio():
    import csv

    from bench.cloud_score import check_freeze, verify

    folder = rooms.ROOT / "results/cloud"
    scores = verify(folder)
    check_freeze(folder, scores)
    with (folder / "summary.csv").open(newline="") as file:
        published = {(r["run"], r["worker"]): r for r in csv.DictReader(file)}
    assert published.keys() == scores.keys()
    for group, totals in scores.items():
        for field, value in totals.items():
            assert published[group][field] == ("" if value is None else str(value)), (group, field)


@pytest.mark.asyncio
async def test_short_unfinished_request_does_not_release_a_clarification(call):
    draft = Draft("Could you please")
    draft.intent = asyncio.get_running_loop().create_future()
    draft.intent.set_result(False)
    call.publish(draft, "Which subject?")
    call.quiet = 430
    watch = asyncio.create_task(call.settled(draft.text, draft))
    await asyncio.sleep(0.02)
    assert not watch.done()
    call.quiet = 0
    assert not await watch


@pytest.mark.asyncio
async def test_all_recognizers_get_identical_real_frames_and_prepaid_minutes(call):
    sockets = [MagicMock(closed=False) for i in range(3)]
    for s in sockets:
        s.receive_json = AsyncMock(return_value={"type": "Connected"})
        s.send_bytes = AsyncMock()
    call.session = MagicMock(ws_connect=AsyncMock(side_effect=sockets))
    await call.listen()
    assert call.meter.total() == {"deepgram": 60_000}
    await call.send(b"ab" * 320)
    assert [a.args[0] for a in call.dg.send_bytes.await_args_list] == [bytes(1280), b"ab" * 320]
    for s in sockets[1:]:
        s.send_bytes.assert_awaited_once_with(b"ab" * 320)
    await asyncio.gather(*call.readers.values())
