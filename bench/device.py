"""Exercise the live call with a recorded caller. The agent only gets microphone audio."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import tempfile
import time
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from pathlib import Path

import numpy as np
import soundfile as sf
from playwright.async_api import async_playwright
from scipy.signal import correlate, resample_poly

from bench.fixtures import RATE
from bench.scoring import speech_regions
from bench.trial import Journal, freeze
from control.app import configure
from control.rooms import CONVERSATION_ADAPTER, ROOT, Lab, child_env
from control.site import Site
from workers.common import ADAPTIVE_STRATEGIES, CLOUD_STRATEGIES, LOCAL_DELIVERY, PREVIEW_ASR
from workers.vocabulary import VOCABULARY_STRATEGIES

# Observe the same two-channel recorder as a microphone user. No SDK timestamps in the score.
MIC = """() => {
    const ctx = new AudioContext({sampleRate:48000})
    const input = ctx.createMediaStreamDestination()
    // Keep the simulated microphone connected before, between and after utterances.
    // This source contributes zeros only, with no delay or change to ask() scheduling.
    const silence = ctx.createBufferSource()
    silence.buffer = ctx.createBuffer(1, 128, ctx.sampleRate)
    silence.loop = true
    silence.connect(input)
    silence.start()
    navigator.mediaDevices.getUserMedia = async () => {
        await ctx.resume()
        return input.stream
    }
    const pc = new Set()
    window.RTCPeerConnection = class extends RTCPeerConnection {
        constructor(...args) {
            super(...args)
            pc.add(this)
        }
    }
    window.inboundStats = async () => {
        const rows = []
        for(const peer of pc) {
            if (peer.connectionState==='closed') continue
            const stats = await peer.getStats()
            stats.forEach(s=>{
                if(s.type!=='inbound-rtp'||s.kind!=='audio') return
                const row = {peer:[...pc].indexOf(peer), frames:framesSeen}
                for(const k of ['id','timestamp','ssrc','packetsReceived','packetsLost','jitter',
                    'jitterBufferDelay','jitterBufferTargetDelay','jitterBufferMinimumDelay',
                    'jitterBufferEmittedCount','concealedSamples','silentConcealedSamples',
                    'totalSamplesReceived','packetsDiscarded','concealmentEvents',
                    'insertedSamplesForDeceleration','removedSamplesForAcceleration']) {
                    if(s[k] !== undefined) row[k] = s[k]
                }
                rows.push(row)
            })
        }
        return rows
    }
    const observed = []
    window.failedRecording = async () => {
        const stats = {frames:framesSeen, gaps:[...gaps], callback_delays:[...callbackDelays]}
        if (!stats.frames) return {...stats, pcm:""}
        const blob = new Blob(observed)
        const pcm = await new Promise((resolve, reject) => {
            const reader = new FileReader()
            reader.onload = () => resolve(reader.result.split(',')[1])
            reader.onerror = () => reject(reader.error)
            reader.readAsDataURL(blob)
        })
        return {...stats, pcm}
    }
    window.framesSeen = 0
    window.gaps = []
    window.callbackDelays = []
    let previousCallback
    window.AudioWorkletNode = class extends AudioWorkletNode {
        constructor(...args) {
            super(...args)
            if (args[1] === 'duplex') this.port.addEventListener('message', ({data})=>{
                if (data.skipped) gaps.push([data.position,data.skipped])
                if (data.samples) {
                    observed.push(data.samples)
                    const now = performance.now()
                    if (previousCallback !== undefined && now - previousCallback > 120) {
                        callbackDelays.push([framesSeen, Math.round(now - previousCallback)])
                    }
                    previousCallback = now
                    framesSeen += data.samples.length / 2
                    if (data.samples.some((v,i)=>i%2 && Math.abs(v)>620)) {
                        if (!last) window.firstHeard = framesSeen
                        if (!last || framesSeen-last > 10560) window.latestOnset = framesSeen
                        last = framesSeen
                    }
                }
            })
        }
    }
    window.last = 0
    window.ask = b64 => {
        const data = new Float32Array(Uint8Array.from(atob(b64), c => c.charCodeAt(0)).buffer)
        const source = ctx.createBufferSource()
        source.buffer = ctx.createBuffer(1,data.length,48000)
        source.buffer.copyToChannel(data,0)
        source.connect(input)
        last = 0
        window.firstHeard = 0
        window.latestOnset = 0
        source.start()
        return framesSeen
    }
}"""


class HostSampler:
    """Controller scheduling and load during a call, never part of scoring.

    Sample one monotonic deadline at a time. A stall counts once instead of
    replaying all the missed callbacks, which could worsen an overload.
    """

    interval = 0.25

    def __enter__(self):
        self.loop = asyncio.get_running_loop()
        self.start = self.loop.time()
        self.stats = {"peak_delay_ms": 0, "callbacks": 0, "over_20ms": 0, "load": []}
        self.last_sample = -float("inf")
        self._tick(self.start, None)
        return self.stats

    def _tick(self, now, due, *, closing=False):
        if due is not None:
            delay = max(0, (now - due) * 1000)
            self.stats["callbacks"] += 1
            self.stats["peak_delay_ms"] = max(self.stats["peak_delay_ms"], round(delay, 3))
            self.stats["over_20ms"] += int(delay > 20)
        if closing or now - self.last_sample >= 2:
            self.stats["load"].append([round(now - self.start, 3), *os.getloadavg()])
            self.last_sample = now
        if not closing:
            self.due = now + self.interval
            self.timer = self.loop.call_at(self.due, self._sample)

    def _sample(self):
        self._tick(self.loop.time(), self.due)

    def __exit__(self, *exc):
        self.timer.cancel()
        now = self.loop.time()
        self._tick(now,self.due if now >= self.due else None,closing=True)


def read_inputs(path, rate):
    scenario = json.loads(path.read_text())
    clips = []
    for turn in scenario["turns"]:
        source = (path.parent / turn["file"]).resolve()
        if source.parent != path.parent.resolve() or source.suffix.lower() not in {".flac", ".wav"}:
            raise ValueError("Expected a local audio file next to the manifest")
        x, sr = sf.read(source, dtype="float32")
        if x.ndim != 1 or not 0 < turn["end_ms"] <= len(x) * 1000 / sr or not np.isfinite(x).all():
            raise ValueError("Expected mono speech and an end-of-speech mark within the clip")
        clips.append(np.clip(resample_poly(x, rate, sr), -1, 1))
    return scenario, clips


def score(data, rate, turns, clips, offsets, gaps=()):
    """Align caller waveforms, then score the first new response, including any early start."""
    starts = []
    for turn, clip, guess in zip(turns, clips, offsets, strict=True):
        left = max(0, guess - rate // 5)
        x = data[left : guess + len(clip) + rate // 2, 0].astype(np.float32) / 32768
        if len(x) < len(clip):
            raise ValueError("Incomplete caller recording")
        index = int(np.argmax(correlate(x, clip, mode="valid")))
        start = left + index
        starts.append(start)
        reference_end = round(turn["end_ms"] * rate / 1000)
        # A virtual mic may drift by a packet mid-sentence. Confirm the end independently.
        tail = clip[max(0, reference_end - rate // 2) : reference_end]
        lo = max(0, start + reference_end - len(tail) - rate // 20)
        window = data[lo : start + reference_end + rate // 20, 0].astype(np.float32)
        offset = int(np.argmax(correlate(window, tail, mode="valid")))
        correlation = np.corrcoef(window[offset : offset + len(tail)], tail)[0, 1]
        turn.update(end=lo + offset + len(tail), aligned=bool(correlation >= 0.98))
    speech = speech_regions(data[:, 1], rate)
    for i, (turn, start) in enumerate(zip(turns, starts, strict=True)):
        end = turn["end"]
        bound = starts[i + 1] if i + 1 < len(starts) else len(data)
        first = next((a for a, b in speech if start <= a < bound), None)
        if any(
            pos <= (bound if first is None else first) and pos + abs(count) > start
            for pos, count in gaps
        ):
            turn["aligned"] = False
        turn.update(
            start=start,
            end=end,
            first=first,
            ms=round((first - end) * 1000 / rate, 3) if first is not None else None,
        )


@asynccontextmanager
async def retain_on_failure(page, lab):
    """Keep diagnostic evidence on failures, without changing their status.

    The recorder already retains the stereo Int16 chunks. Refer to those same
    buffers and only serialize them on the failure path. A renderer crash may
    leave no retrievable audio. Preserve the trace and the original exception.
    """
    context = dict(offsets=[], inbound=[])
    try:
        yield context
    except BaseException as exc:
        if "events" not in context:
            context["events"] = getattr(lab.active, "events", [])
        try:
            async with asyncio.timeout(8):
                snapshot = await page.evaluate("window.failedRecording()")
                if snapshot:
                    pcm = base64.b64decode(snapshot.pop("pcm"), validate=True)
                    if len(pcm) != 4 * snapshot["frames"]:
                        raise ValueError("Incomplete frame")
                    context["recorder"] = snapshot
                    if pcm:
                        context["samples"] = np.frombuffer(pcm, "<i2").reshape(-1, 2)
        except (Exception, asyncio.CancelledError) as error:
            context["capture_failure"] = type(error).__name__
        exc.incomplete_browser_call = context
        raise


def preserve_failed_call(output, exc, host, worker):
    """Journal.failed seals these files. They are never eligible for credit."""
    saved = getattr(exc, "incomplete_browser_call", None)
    if saved is None:
        return
    info = dict(saved)
    samples = info.pop("samples", None)
    info.update(
        incomplete=True, worker=worker, failure=type(exc).__name__, controller=host, rate=RATE
    )
    if samples is not None:
        target = output.with_suffix(".flac")
        with target.open("xb") as stream:
            sf.write(stream, samples, RATE, format="FLAC", subtype="PCM_16")
        info["recording_sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
    with output.open("x") as stream:
        json.dump(info, stream, indent=2)
        stream.write("\n")


async def browser_call(lab, worker, setting, scenario, clips, *, tuned=False, before_turn=None):
    site = Site()
    configure(site, lab)
    async with site, async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=os.getenv("CHROMIUM_PATH"),
            env=child_env(),
            args=[
                "--mute-audio",
                "--use-fake-device-for-media-stream",
                "--autoplay-policy=no-user-gesture-required",
            ],
        )
        page = await browser.new_page()
        await page.goto(site.url)
        await page.select_option("#worker", worker)
        await page.select_option("#setting", setting)
        if tuned:
            await page.select_option("#training", "conversation", timeout=5000)
        await page.fill("#notes", scenario.get("notes", ""))
        await page.evaluate(MIC)
        async with retain_on_failure(page, lab) as context:
            await page.click("#call")
            await page.wait_for_function(
                "['Listening','Could not connect','Call ended'].includes(document.querySelector('#phase').textContent)",
                timeout=60000,
            )
            if not lab.active:
                raise RuntimeError(await page.inner_text("#notice"))
            events = context["events"] = lab.active.events
            offsets = context["offsets"]
            await asyncio.sleep(0.7)
            inbound = context["inbound"]
            inbound.append(await page.evaluate("inboundStats()"))
            for turn, clip in zip(scenario["turns"], clips, strict=True):
                if before_turn is not None:
                    await before_turn(page, turn)
                audio = base64.b64encode(clip.astype("<f4").tobytes()).decode()
                turn["ns"] = time.monotonic_ns()
                start = await page.evaluate("audio=>ask(audio)", audio)
                offsets.append(start)
                end = start + round(turn["end_ms"] * RATE / 1000)
                # The driver waits for actual returned sound. A missing turn remains in the recording.
                await page.wait_for_function(
                    """([until,end,barge,repair]) => document.querySelector('#call').textContent==='Start call' || framesSeen > until &&
                    (last > end && (!repair || latestOnset >= end)
                        ? (barge || framesSeen-last>60000) : framesSeen-end>480000)""",
                    arg=[start + len(clip) + 5000,end,turn.get("interrupt",False),
                         len(offsets)>1 and scenario["turns"][len(offsets)-2].get("interrupt",False)],
                    timeout=120000,
                )
                if await page.inner_text("#call") == "Start call":
                    print("Disconnected", [e for e in events if e["event"] in
                          ("failure", "pcm_uplink", "packet_gap", "error", "provider_error")])
                    raise RuntimeError(await page.inner_text("#notice"))
                if turn.get("interrupt"):
                    await page.wait_for_function("!firstHeard || framesSeen >= firstHeard + 43200", timeout=5000)
                inbound.append(await page.evaluate("inboundStats()"))
                print(
                    worker,
                    setting,
                    len(offsets),
                    [e.get("text") for e in events if e["event"] == "final" and e["ns"] >= turn["ns"]],
                    flush=True,
                )
            await page.click("#call")
            await page.wait_for_function("document.querySelector('#call').textContent==='Start call'")
            with tempfile.TemporaryDirectory() as tmp:
                async with page.expect_download() as download:
                    await page.click("#save")
                path = Path(tmp) / "mic.wav"
                await (await download.value).save_as(path)
                data, sr = sf.read(path, dtype="int16")
            if sr != RATE or len(data) != await page.evaluate("framesSeen"):
                raise ValueError("Recorder length mismatch")
            stats = {
                "gaps": await page.evaluate("gaps"),
                "chromium": browser.version,
                "inbound": inbound,
                "callback_delays": await page.evaluate("callbackDelays"),
            }
            await browser.close()
    return data, events, offsets, stats


async def sip_call(bridge, worker, setting, scenario, clips):
    lab = bridge.lab
    rate = 8000
    pcm = np.zeros((rate * 60 * min(20, len(clips)), 2), dtype="<i2")
    offsets = []
    next_at = 0
    barge_at = None
    prior=onset=0

    def advance(now, last):
        nonlocal next_at,barge_at,prior,onset
        if last>prior:
            if not prior or last-prior>rate*0.22:
                onset=last
            prior=last
        lab.active_info["heartbeat"] = time.monotonic()
        if offsets:
            previous = scenario["turns"][len(offsets) - 1]
            end = offsets[-1] + round(previous["end_ms"] * rate / 1000)
            repair = len(offsets)>1 and scenario["turns"][len(offsets)-2].get("interrupt")
            pending=last<=end or (repair and onset<end)
            if now < next_at or (pending and now - end < rate * 10):
                return False
            if last > end:
                if previous.get("interrupt"):
                    # Leave the same speech lead as WebRTC, independent of the setting's delay.
                    # The caller below is scheduled 100 ms into the future.
                    if barge_at is None:
                        barge_at = last + int(rate * 0.8)
                    if now < barge_at:
                        return False
                elif now - last < rate * 1.25:
                    return False
        if len(offsets) == len(clips):
            return True
        turn = scenario["turns"][len(offsets)]
        turn["ns"] = time.monotonic_ns()
        start = max(rate, now + rate // 10)
        clip = clips[len(offsets)]
        pcm[start : start + len(clip), 0] = np.rint(clip * 32767).astype("<i2")
        offsets.append(start)
        next_at = start + len(clip)
        barge_at = None
        print(worker, setting, len(offsets), flush=True)
        return False

    info = await lab.start(worker, "live", eagerness=setting, notes=scenario.get("notes", ""))
    try:
        async with bridge.connect(info) as call:
            data = await call.stream(pcm, advance)
    finally:
        events = await lab.stop(info["room"])
    if not (call.stats["auth"] and call.stats["bye_ok"] and call.stats["codec"] == "PCMU"):
        raise RuntimeError("Incomplete SIP call")
    return data, events, offsets, call.stats


async def main(args):
    if args.cloud and (args.large or args.adapter or args.tuned or args.concise
                       or args.eagerness not in ("low", "medium", "high")):
        raise ValueError("Cloud calls use low, medium or high and no local model options")
    if args.tuned and (args.sip or args.adapter or args.large):
        raise ValueError("--tuned selects the fine-tuned model in the 2B browser interface")
    if args.impairment and not args.sip:
        raise ValueError("Packet simulation requires --sip")
    controls = getattr(args, "spoken_controls", False)
    if getattr(args, "direct_values", False) and (
        not args.cloud or args.strategy not in VOCABULARY_STRATEGIES
    ):
        raise ValueError("Direct values require a primary adaptive Flux stream")
    if getattr(args, "complete_voice", False) and (
        not args.cloud or args.strategy not in {"adaptive", "assisted"}
    ):
        raise ValueError("Complete phrase delivery requires adaptive or assisted Flash speech")
    if getattr(args, "verify_missed", False) and not getattr(args, "clarify_missed", False):
        raise ValueError("Source checks require missed speech clarification")
    if getattr(args, "clarify_missed", False) and (
        not args.cloud or args.strategy not in {"adaptive", "assisted"}
    ):
        raise ValueError("Clarifying missed audio requires adaptive or assisted Flash speech")
    if getattr(args, "recover_speech", False) and (
        not args.cloud or args.strategy not in {"adaptive", "assisted"}
    ):
        raise ValueError("Voice recovery requires adaptive or assisted Flash speech")
    if getattr(args, "guard_last_word", False) and (
        not args.cloud or args.strategy not in VOCABULARY_STRATEGIES
    ):
        raise ValueError("The last-word guard requires an adaptive Flux stream")
    if controls and (not args.cloud or args.strategy not in VOCABULARY_STRATEGIES):
        raise ValueError("Spoken controls require a primary adaptive Flux stream")
    resolve = getattr(args, "resolve_disputes",False)
    if resolve and (not args.cloud or args.strategy not in VOCABULARY_STRATEGIES):
        raise ValueError("Dispute resolution requires a primary adaptive Flux stream")
    if getattr(args, "worded", False) and (not args.cloud or args.strategy != "assisted"):
        raise ValueError("Private spelling requires the assisted strategy")
    if getattr(args,"join_previews",False) and (not args.cloud or args.strategy not in {"assisted","local-voice"}):
        raise ValueError("Joining previews requires assisted or local-voice")
    switches = (
        args.native_end or args.text_only or args.confirmed_only or args.max_drafts is not None
        or getattr(args, "clarify_ambiguity", False)
    )
    if switches and (not args.cloud or args.strategy not in ADAPTIVE_STRATEGIES):
        raise ValueError("Use the adaptive cloud family for controlled comparisons")
    if args.short_buffer and not args.sip:
        raise ValueError("--short-buffer requires --sip")
    rate = 8000 if args.sip else RATE
    call = sip_call if args.sip else partial(browser_call, tuned=args.tuned)
    if args.resume and not args.separate:
        raise ValueError("--resume works only with independent, single-turn calls")
    args.out.mkdir(parents=True, exist_ok=args.resume)
    scenario, _ = read_inputs(args.input, rate)
    if any("notes" in t for t in scenario["turns"]) and not args.separate:
        raise ValueError("Per-question notes require separate calls")
    journal = None
    if args.record or (args.cloud and args.strategy in ADAPTIVE_STRATEGIES):
        journal = Journal(args, scenario)
    if args.keep_going and not journal:
        raise ValueError("Continuing after failure requires a recorded trial")
    try:
        await _run(args, rate, call, journal)
        if journal:
            if freeze(args, scenario) != json.loads((journal.path / "plan.json").read_text()):
                journal.mark("inputs_changed")
                raise RuntimeError("The plan or source changed during the trial")
            journal.mark("finished")
    except BaseException as exc:
        if journal:
            journal.failed(exc)
        raise


async def _run(args, rate, call, journal):
    controls = getattr(args, "spoken_controls", False)
    failures = []
    consecutive = 0
    async with AsyncExitStack() as stack:
        redis = None
        if args.sip:
            from bench.sip import Bridge, database

            redis = await stack.enter_async_context(database())
        if args.large and args.adapter:
            raise ValueError("The adapter belongs to the 2B model")
        lab = await stack.enter_async_context(
            Lab(local=not args.cloud, paid=args.cloud, cloud=args.cloud, interactive=True,
                redis=redis, large=args.large, cloud_strategy=args.strategy, pcm=args.pcm,
                isolated_input=getattr(args, "isolated_input", False), preview_asr=getattr(args, "preview_asr", None))
        )
        lab.experiment = dict(native_end=args.native_end,text_only=args.text_only,
                              confirmed_only=args.confirmed_only,max_drafts=args.max_drafts)
        if getattr(args, "direct_values", False):
            lab.experiment["direct_values"] = True
        if getattr(args, "complete_voice", False):
            lab.experiment["complete_voice"] = True
        if getattr(args, "clarify_missed", False):
            lab.experiment["clarify_missed"] = True
        if getattr(args, "verify_missed", False):
            lab.experiment["verify_missed"] = True
        if getattr(args, "recover_speech", False):
            lab.experiment["recover_speech"] = True
        if getattr(args, "guard_last_word", False):
            lab.experiment["guard_last_word"] = True
        if getattr(args, "clarify_ambiguity", False):
            lab.experiment["clarify_ambiguity"] = True
        if getattr(args, "worded", False):
            lab.experiment["worded"] = True
        if getattr(args, "join_previews", False):
            lab.experiment["join_previews"] = True
        if controls:
            lab.experiment["spoken_controls"] = True
        if getattr(args,"resolve_disputes",False):
            lab.experiment["resolve_disputes"] = True
        lab.adapter = args.adapter
        adapter = CONVERSATION_ADAPTER if args.tuned else args.adapter
        lab.delivery = LOCAL_DELIVERY if args.concise else ""
        variant = dict(
            **({"cloud": True, "strategy": args.strategy, "pcm": args.pcm} if args.cloud else {}),
            isolated_input=lab.isolated_input,
            preview_asr=lab.preview_asr,
            concise=args.concise,
            adapter=hashlib.sha256(adapter.read_bytes()).hexdigest() if adapter else None,
        )
        if args.cloud:
            variant["engine_sha256"] = hashlib.sha256((ROOT/"workers/cloud.py").read_bytes()).hexdigest()
            variant["tiers_sha256"] = hashlib.sha256((ROOT/"workers/tiers.py").read_bytes()).hexdigest()
            variant["answer_profile"] = lab.answer_profile
            if args.strategy in ADAPTIVE_STRATEGIES:
                variant["experiment"]=lab.experiment
                variant["implementation"] = {
                    f: hashlib.sha256((ROOT / "workers" / f).read_bytes()).hexdigest()
                    for f in ("adaptive.py", "answer.py", "phonetics.py", "turn_policy.py", "voice_input.py",
                              "voice_output.py", "voice_streams.py", "response_text.py", "playout.py", "common.py",
                              "clarification.py", "end_guard.py", "voice_recovery.py", "packet_window.py",
                              "missed.py", "joint_hearing.py",
                              "worded.py",
                              *(("join_previews.py",) if getattr(args, "join_previews", False) else ()),
                              "spoken_controls.py", *(("controls.txt",) if controls else ()),
                              "livekit/agent.py", "pipecat/agent.py", "livekit/local.py", "pipecat/local.py",
                              *(("assisted.py", "recognize.py", "check_speech.py") if args.strategy in {"assisted", "local-voice"} else ()),
                              *(("check_speech.py",) if args.strategy == "hybrid-v2" else ()),
                              *(("hybrid.py", "recognize.py", "local.py") if args.strategy in {"hybrid", "hybrid-v2", "local-voice"} else ()))
                }
        caller = (
            await stack.enter_async_context(Bridge(lab, short_buffer=args.short_buffer, impairment=args.impairment,seed=args.seed))
            if args.sip
            else lab
        )
        for worker in args.worker:
            scenario, clips = read_inputs(args.input, rate)
            size = 1 if args.separate else len(clips)
            if args.only is not None and (not args.separate or not 1 <= args.only <= len(clips)):
                raise ValueError("--only requires an existing single turn and --separate")
            for start in range(0, len(clips), size):
                if args.only is not None and start + 1 != args.only:
                    continue
                part = clips[start : start + size]
                turns = scenario["turns"][start : start + size]
                notes = turns[0].get("notes", scenario.get("notes", "")).strip()
                if len(notes)>600 or "\x00" in notes:
                    raise ValueError("Expected up to 600 characters of call notes")
                batch = dict(notes=notes, turns=turns)
                label = f"{worker}-{start + 1:02d}" if args.separate else worker
                output = args.out / (label + ".json")
                if journal and args.record and label in journal.previous_misses:
                    print(label, "retained failed attempt", flush=True)
                    failures.append(label)
                    continue
                if output.exists() or output.with_suffix(".flac").exists():
                    saved = json.loads(output.read_text())
                    if not (
                        args.resume
                        and output.with_suffix(".flac").is_file()
                        and saved.get("variant", {"concise": False, "adapter": None}) == variant
                        and saved.get("large", False) == args.large
                        and saved["network"].get("short_buffer", False) == args.short_buffer
                        and saved["worker"] == worker
                        and saved["rate"] == rate
                        and saved["eagerness"] == args.eagerness
                        and saved["notes"] == batch["notes"]
                        and "ms" in saved["turns"][0]
                        and turns[0].items() <= saved["turns"][0].items()
                    ):
                        raise ValueError(f"Cannot resume incompatible recording {output}")
                    print(label, "retained", flush=True)
                    continue
                if journal:
                    journal.begin(label)
                try:
                    with HostSampler() as host:
                        data, events, offsets, stats = await call(caller, worker, args.eagerness, batch, part)
                    stats["controller"] = host
                    consecutive = 0
                except BaseException as exc:
                    if journal and hasattr(exc, "incomplete_browser_call"):
                        try:
                            preserve_failed_call(output, exc, host, worker)
                        except Exception as capture:
                            print("Evidence capture failed", label, type(capture).__name__, flush=True)
                    if not isinstance(exc, Exception):
                        raise
                    print("Call failed", label, type(exc).__name__, flush=True)
                    consecutive += 1
                    if (not args.keep_going or consecutive >= 2 or
                            "spending limit" in str(exc) or "credit" in str(exc).casefold()):
                        raise
                    journal.failed(exc)
                    failures.append(label)
                    if lab.active:
                        await lab.stop()
                    continue
                if args.short_buffer:
                    stats["short_buffer"] = True
                record = dict(
                    worker=worker,
                    rate=rate,
                    eagerness=args.eagerness,
                    variant=variant,
                    large=args.large,
                    network=stats,
                    offsets=offsets,
                    events=events,
                    **batch,
                )
                sf.write(output.with_suffix(".flac"), data, rate, subtype="PCM_16")
                if args.cloud or journal:
                    record["recording_sha256"] = hashlib.sha256(output.with_suffix(".flac").read_bytes()).hexdigest()
                try:
                    score(data, rate, turns, part, offsets, stats.get("gaps", []))
                finally:
                    output.write_text(json.dumps(record, indent=2) + "\n")
                if journal:
                    journal.saved(output)
                print(label, {k:v for k,v in stats.items() if k not in {"inbound","simulation","controller"}},
                      [turn["ms"] for turn in turns], flush=True)
    if failures:
        raise RuntimeError(f"Incomplete calls retained in trial journal: {failures}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument(
        "--worker", nargs="+", choices=["livekit", "pipecat"], default=["livekit", "pipecat"]
    )
    cli.add_argument(
        "--eagerness",
        choices=["low", "medium", "high", "adaptive", "balanced", "direct", "direct-guarded"],
        default="medium",
    )
    cli.add_argument("--sip", action="store_true")
    cli.add_argument("--cloud", action="store_true", help="Use the paid, metered cloud pipeline")
    cli.add_argument("--pcm", action="store_true", help="Publish the microphone over LiveKit's WebRTC data channel")
    cli.add_argument("--strategy", choices=CLOUD_STRATEGIES, default="overlap",
                     help="Cloud pipeline. openai is a separate single-provider comparison")
    cli.add_argument(
        "--short-buffer", action="store_true", help="Use the optional lower-buffer local SIP binary"
    )
    cli.add_argument("--large", action="store_true", help="Compare the optional on-device 4B model")
    cli.add_argument("--adapter", type=Path, help="Local GGUF adapter for the separate comparison")
    cli.add_argument("--tuned", action="store_true", help="Use the experimental 2B training choice in the call form")
    cli.add_argument("--concise", action="store_true", help="Add conversational delivery guidance")
    cli.add_argument(
        "--resume", action="store_true", help="Keep completed independent calls after interruption"
    )
    cli.add_argument(
        "--separate", action="store_true", help="Use a fresh room and context for each question"
    )
    cli.add_argument(
        "--only", type=int, help="Replay one numbered clip from a separate follow-up diagnostic"
    )
    cli.add_argument("--record", action="store_true", help="Freeze source and retain the call plan for a baseline")
    cli.add_argument("--keep-going", action="store_true", help="Continue past isolated failures, keeping their attempts")
    from bench.network import PROFILES

    cli.add_argument("--impairment", choices=PROFILES, help="Local SIP only. All profiles use 20 ms playout.")
    cli.add_argument("--seed",type=int,default=0)
    cli.add_argument("--direct-values", action="store_true", help="Allow a single value with units")
    cli.add_argument("--complete-voice", action="store_true", help="Wait for each full Flash phrase")
    cli.add_argument("--verify-missed", action="store_true", help="Check sources after missed speech")
    cli.add_argument("--clarify-missed", action="store_true", help="Ask to repeat after missed speech")
    cli.add_argument("--recover-speech", action="store_true", help="One HTTP recovery for a stalled opening")
    cli.add_argument("--guard-last-word", action="store_true", help="Wait for stronger evidence on uncertain manual ends")
    cli.add_argument("--clarify-ambiguity", action="store_true", help="Ask only when plausible readings change the answer")
    cli.add_argument("--join-previews",action="store_true",help="Schedule private text from overlapping primary and local transcripts")
    cli.add_argument("--spoken-controls",action="store_true",help="Detect spoken pause commands while speaking")
    cli.add_argument("--resolve-disputes",action="store_true",
                     help="Enable Sol Fast for one recognition disagreement or homophone pair in the notes")
    cli.add_argument("--preview-asr", choices=PREVIEW_ASR, help="Private preview for assisted/local-voice")
    cli.add_argument("--isolated-input", action="store_true", help="Bypass LiveKit echo warmup on a separate audio feed")
    cli.add_argument("--native-end",action="store_true",help="Disable manual Flux completion")
    cli.add_argument("--text-only",action="store_true",help="Do not synthesize until turn confirmation")
    cli.add_argument("--confirmed-only",action="store_true",help="No generation or synthesis before confirmation")
    cli.add_argument("--max-drafts",type=int,choices=range(1,9))
    asyncio.run(main(cli.parse_args()))
