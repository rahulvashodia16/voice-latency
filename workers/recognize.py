"""Process a live mono 16 kHz stream. Only received samples advance the pause clock."""

import json
import socket
import sys
from collections import deque
from contextlib import nullcontext
from pathlib import Path

import numpy as np

WAIT_MS = {"high": 176, "medium": 248, "low": 640}
INITIAL_FLOOR = 0.0008


def confirmation_delay(wait, text, question_ms=WAIT_MS["high"]):
    if wait is not None:
        return wait
    # The recognizer infers punctuation from speech. A statement often introduces
    # the question that follows. Allow more time there and on incomplete speech.
    return question_ms if text and text.rstrip().endswith("?") else 560


def transcribe(recognizer, audio):
    stream = recognizer.create_stream()
    # Give the acoustic decoder right context without waiting for more speech.
    stream.accept_waveform(16000, np.pad(np.concatenate(audio), (0, 2048)))
    recognizer.decode_stream(stream)
    return stream.result.text.strip()


def dither(signal, level=8):
    """Add low-level, repeatable dither to a private float32 decoder input only."""
    noise = np.random.default_rng(42).standard_normal(signal.shape, dtype=np.float32)
    return signal + noise * (level / 32768)


def restart_supported(lead, threshold, quiet_rms):
    """Require acoustic support before a new start can cancel a committed answer."""
    # A recurrent VAD can keep scoring silence after an energy-based end.
    # Check only post-end PCM. Include one block of lag for brief corrections.
    frames = np.asarray(lead)
    recent = frames[-2:].reshape(-1, 128)
    if np.any(np.sqrt(np.mean(recent**2, axis=1)) >= threshold):
        return True
    # A soft caller may stay below the absolute activity threshold. Require
    # two consecutive blocks above the preceding quiet, excluding DC, and
    # reject stale evidence on flat input. Refresh the noise reference once
    # the preroll has filled, so a steady new background cannot qualify.
    energy = np.std(frames, axis=1)
    if not np.any(energy[-2:] > 1 / 32768):
        return False
    if len(lead) == lead.maxlen:
        quiet_rms = max(quiet_rms, float(energy.min()))
    rising = energy > max(INITIAL_FLOOR, quiet_rms * 2.2)
    return bool(np.any(rising[:-1] & rising[1:]))


def recognize(
    raw, recognizer, vad, wait, question_ms=WAIT_MS["high"], *,
    decoder=None, recover=False, direct=None, preview=False, guard_restarts=False,
    defer_statements=False, timed_primary=False, controls=None,
):
    decode = decoder or transcribe
    lead = deque(maxlen=10)
    audio = []
    proposal = None
    quiet = inactive = voiced_ms = 0
    prefix = ""
    floor = INITIAL_FLOOR
    tentative = False
    peak = 0.0
    since_decode = 0
    retry_length = 0
    checked = None
    is_request = False
    last_partial = ""
    quiet_rms = None
    observed = proposal_sample = 0

    def message(kind, value, covered=None):
        # Both cursors count real samples, excluding decoder padding. Silence
        # may confirm an earlier window but cannot extend what it decoded.
        if not timed_primary:
            return kind, value
        return kind, value, observed if covered is None else covered, observed

    def snapshot():
        # A partial and a soft-end proposal can use the very same block.
        nonlocal reading
        if not timed_primary or reading is None:
            reading = decode(recognizer, audio)
        return reading

    def with_prefix(text):
        # An empty suffix cannot lend an older chunk fresh coverage.
        if timed_primary and not text.strip():
            return ""
        return (prefix + text).strip()

    while len(block := raw.read(1024)) == 1024:
        if controls is not None:
            try:
                command = controls.recv(256)
            except BlockingIOError:
                pass
            else:
                level, rid = json.loads(command)
                wait = WAIT_MS.get(level)
                if level == "adaptive":
                    question_ms = WAIT_MS["high"]
                    direct = None
                    defer_statements = False
                # A fixed setting supersedes the adaptive grammar decision.
                checked, is_request = None, False
                yield "pause_applied", dict(level=level, request_id=rid, pause_ms=wait or question_ms)
        observed += 512
        reading = None
        confidence = vad.voice_confidence(block)
        x = np.frombuffer(block, "<i2").astype(np.float32) / 32768
        levels = np.sqrt(np.mean(x.reshape(4, 128) ** 2, axis=1))
        threshold = max(0.0025, floor * 2.2)
        if not audio and not prefix:
            lead.append(x)
            if confidence < 0.5:
                if confidence < 0.1:
                    floor = 0.96 * floor + 0.04 * min(float(levels.mean()), 0.012)
                continue
            if quiet_rms is not None and not restart_supported(lead, threshold, quiet_rms):
                continue
            yield message("start", "")
            audio.extend(lead)
            lead.clear()
            inactive = quiet = since_decode = voiced_ms = 0
            peak = 0.0
        else:
            audio.append(x)
        # The VAD can still find a pause when a fan or traffic keeps the energy above threshold.
        inactive = inactive + 32 if confidence < 0.15 else 0
        peak = max(peak * 0.93, float(levels.max()))
        soft = max(threshold, min(0.025, peak * 0.15))
        active = np.flatnonzero(levels >= threshold)
        if defer_statements and active.size and confidence >= 0.5:
            voiced_ms += 32
        if active.size and inactive < 96:
            quiet = int(3 - active[-1]) * 8
            if proposal is not None and (not tentative or float(levels.max()) >= 1.5 * soft):
                if proposal:
                    yield message("resume", "")
                proposal = None
                tentative = False
                retry_length = 0
        else:
            quiet += 32
        since_decode += 1
        # The hybrid comparison has a downstream semantic hold. Give its
        # planner causal previews of the growing audio, without moving the
        # primary decoder's endpoint or modifying the samples it sees.
        if ((preview or timed_primary) and len(audio) >= 15 and len(audio) % 4 == 0 and quiet < 16
                and proposal is None and since_decode >= 3):
            partial = with_prefix(snapshot())
            if partial and partial != last_partial:
                yield message("partial", partial)
                last_partial = partial
        # Only the adaptive option speculates on a soft ending. Never release
        # that audio unless a second decode at a real pause confirms the words.
        dropping = (
            wait is None and since_decode >= 10 and peak > 3 * threshold and max(levels[-2:]) < soft
        )
        if proposal is None and (quiet >= (16 if wait is None else 32) or dropping):
            tentative = quiet < 16
            proposal = with_prefix(snapshot())
            proposal_sample = observed
            retry_length = len(audio) if recover and not tentative and not proposal else 0
            since_decode = 0
            if proposal:
                yield message("draft", proposal, proposal_sample)
        elif tentative and quiet >= 32:
            current = with_prefix(snapshot())
            proposal_sample = observed
            retry_length = len(audio) if recover and not current else 0
            tentative = False
            since_decode = 0
            if current != proposal:
                if proposal:
                    yield message("resume", "")
                proposal = current
                if proposal:
                    yield message("draft", proposal, proposal_sample)
        # A near-silent band in telephone speech can leave the acoustic decoder
        # with no words. Retry the identical window once, after real quiet. Do
        # not replace any nonempty text or feed the altered samples to the VAD.
        if retry_length and quiet >= 96 and proposal == "" and not tentative:
            samples = np.concatenate(audio[:retry_length])
            retry_length = 0
            if np.sum(np.max(np.abs(samples.reshape(-1, 512)), axis=1) > 0.01) >= 3:
                recovered = decode(recognizer, [dither(samples)]).strip()
                proposal = with_prefix(recovered) if timed_primary else recovered
                yield message("retry", bool(proposal), proposal_sample)
                if proposal:
                    yield message("draft", proposal, proposal_sample)
        # The optional grammar check runs once per distinct complete-looking
        # proposal during genuine quiet. The time spent in it never counts as quiet.
        if (direct is not None and wait is None and not tentative and quiet>=96
                and proposal and proposal.endswith((".", "!")) and proposal != checked):
            checked=proposal
            is_request=direct(proposal)
            yield message("syntax", is_request)
        delay = question_ms if is_request and proposal == checked else confirmation_delay(wait, proposal, question_ms)
        if preview:
            delay = question_ms
        elif (
            defer_statements
            and voiced_ms >= 1000
            and proposal
            and proposal == checked
            and not is_request
            and len(proposal.split()) >= 3
        ):
            # Allow a longer, non-direct statement to introduce a follow-up.
            # Only received audio counts. Preserve the existing short-turn path.
            delay = max(delay, 720)
        if quiet >= delay and not tentative:
            yield message("end", proposal or "", proposal_sample)
            quiet_rms = None
            if guard_restarts and proposal:
                # Use the final 96 ms of received quiet, never later PCM.
                quiet_rms = float(np.sqrt(np.mean(np.square(audio[-3:]))))
            audio.clear()
            last_partial = ""
            prefix = ""
            proposal = None
            retry_length = 0
            checked = None
            is_request = False
        elif len(audio) >= 625 and (proposal is None or tentative):
            # Bound acoustic context on long monologues without ending the caller's turn.
            if proposal:
                yield message("resume", "")
            proposal = None
            tentative = False
            prefix += snapshot() + " "
            audio.clear()


def primary_v2(raw, model, vad, *, decoder=None):
    """Emit (kind, value, covered_sample, observed_sample) on the 16 kHz input clock."""
    return recognize(
        raw, model, vad, None, decoder=decoder, recover=True,
        guard_restarts=True, timed_primary=True,
    )


def dither_copy(audio):
    # Band-limited audio can leave empty high-frequency bands. Change
    # the decoder copy only. Keep VAD and primary decoding untouched.
    y = dither(np.concatenate(audio))
    return [np.clip(np.rint(32768 * y), -32768, 32767) / 32768]


def private_preview(raw, model, vad, output, *, timed=False, add_dither=False, retry_empty=False):
    """Keep VAD live while an independent reader decodes the latest snapshot.

    Each job references an immutable tuple of prior input blocks. Decoding can
    skip superseded hypotheses without dropping microphone samples. The primary
    recognizer remains the sole source of text permitted to end the turn.
    """
    import threading

    if add_dither and retry_empty:
        raise ValueError("Select one dither strategy")
    state = threading.Condition()
    segment = 0
    pending = None
    done = False
    failure = None

    class Capture:
        received = 0

        def read(self, size):
            chunk = raw.read(size)
            self.received += len(chunk)
            return chunk

    capture = Capture()

    def deliver(kind, text, sample):
        data = (kind,text,sample) if timed else (kind,text)
        print(json.dumps(data), file=output, flush=True)

    def schedule(_, audio):
        nonlocal pending
        with state:
            if failure:
                raise RuntimeError("Preview stopped") from failure
            pending = (segment,tuple(audio),capture.received // 2)
            state.notify()
        # The regular synchronous decoder's proposal must never escape here.
        return ""

    def has_work():
        return pending is not None or done

    def decode_latest():
        nonlocal pending,failure
        prior = None
        try:
            while True:
                with state:
                    state.wait_for(has_work)
                    if pending is None:
                        return
                    turn, audio, sample = pending
                    pending = None
                text = transcribe(model, dither_copy(audio) if add_dither else audio).strip()
                if not text and retry_empty:
                    # Prefer a newer snapshot or a new turn to retrying a
                    # blank. A second decode never extends the sample clock.
                    with state:
                        if turn != segment or pending is not None:
                            continue
                        if timed and capture.received // 2 - sample > 7200:
                            continue
                    text = transcribe(model, dither_copy(audio)).strip()
                    if timed:
                        with state:
                            deliver("redecode", bool(text), sample)
                with state:
                    if turn==segment and text and prior!=(turn,text):
                        deliver("partial",text,sample)
                        prior=(turn,text)
        except Exception as exc:
            with state:
                failure=exc

    thread=threading.Thread(target=decode_latest,daemon=True)
    thread.start()
    try:
        for event,_ in recognize(capture if timed else raw,model,vad,None,decoder=schedule,preview=True):
            if event=="start":
                with state:
                    segment+=1
                    pending=None
                    deliver("start","",capture.received // 2)
    finally:
        with state:
            done=True
            state.notify_all()
        thread.join(timeout=1)
    if failure:
        raise RuntimeError("Preview stopped") from failure


def make_recognizer():
    import sherpa_onnx

    root = Path(".local/models/parakeet")
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        tokens=str(root / "tokens.txt"),
        encoder=str(root / "encoder.int8.onnx"),
        decoder=str(root / "decoder.int8.onnx"),
        joiner=str(root / "joiner.int8.onnx"),
        model_type="nemo_transducer",
        feature_dim=80,
        num_threads=3,
    )


def main():
    from pipecat.audio.vad.silero import SileroVADAnalyzer

    mode = sys.argv[1]
    preview_asr = sys.argv[2] if mode == "private-preview" and len(sys.argv) > 2 else "small"
    if mode == "primary-v2" or preview_asr in {"v2", "v2-dither", "v2-retry"}:
        from workers.check_speech import decoder
        recognizer = decoder("v2")
    elif preview_asr in {"small", "small-dither", "small-retry"}:
        recognizer = make_recognizer()
    else:
        raise ValueError("Unknown private decoder")
    vad = SileroVADAnalyzer()
    vad.set_sample_rate(16000)
    if mode == "primary-v2":
        print("ready", flush=True)
        for event in primary_v2(sys.stdin.buffer, recognizer, vad):
            print(json.dumps(event), flush=True)
        return
    guard_restarts = mode == "direct-guarded"
    if guard_restarts:
        mode = "direct"
    wait = None if mode in {"adaptive", "balanced", "direct", "preview", "private-preview"} else WAIT_MS[mode]
    question_ms = WAIT_MS["medium" if mode in {"balanced","direct"} else "high"]
    if mode == "direct":
        from workers.grammar import DirectRequest
        context=DirectRequest()
    else:
        context=nullcontext()
    channel = nullcontext()
    if len(sys.argv) == 4 and sys.argv[2] == "--pause-fd":
        channel = socket.socket(fileno=int(sys.argv[3]))
        channel.setblocking(False)
    with context as direct, channel as controls:
        print("ready", flush=True)
        if mode=="private-preview":
            private_preview(sys.stdin.buffer, recognizer, vad, sys.stdout, timed=True,
                            add_dither=preview_asr.endswith("-dither"),
                            retry_empty=preview_asr.endswith("-retry"))
            return
        for event in recognize(
            sys.stdin.buffer, recognizer, vad, wait, question_ms, recover=True,
            direct=direct, preview=mode == "preview", guard_restarts=guard_restarts,
            defer_statements=guard_restarts,
            **({"controls": controls} if controls is not None else {}),
        ):
            print(json.dumps(event), flush=True)


if __name__ == "__main__":
    main()
