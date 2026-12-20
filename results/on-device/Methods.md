# How to audit the on-device tests

Each implementation joins its own room on the same LiveKit server, with the same local speech recognizer, text model and voice. The frameworks run in separate Python processes. The browser connects to the room directly. The telephone caller connects through a local LiveKit SIP bridge. Both paths send speech in real time.

The test machine was an Apple M4 Mac mini with 10 CPU cores, 16 GB of memory and macOS 27.0. The service used LiveKit Server 1.14.1, LiveKit Agents 1.9.4, Pipecat 1.18.0, sherpa-onnx 1.12.40 and ptts 0.9.0. Llama.cpp reported build 12774, commit `171527522`. The [model installer](../../scripts/models.py) pins the model files by SHA-256. The release includes the two small adapters and their validation records. Setup fetches the base model, recognition model and voice. Training used a separate MLX environment. Timed calls ran one at a time.

## What reaches the agent

The [test driver](../../bench/device.py) knows the recording and its timing marks. The workers receive a stream of samples and the optional notes visible to the person starting a call. They do not get the file path, expected answer, turn number from the driver or future speech. The [server](../../control/rooms.py) rejects preset history, benchmark conditions and provider modes on the local route. No component looks up an answer by question. The cloud study included a restricted predictive shortcut and is labelled separately.

1. **Hear the caller.** [Parakeet TDT](../../workers/recognize.py) decodes the audio heard so far. Silero finds speech. The recognizer takes 32 ms blocks, retains up to 320 ms of leading sound and estimates background energy between turns. It appends 128 ms of zeros to the decoder's copy for acoustic context. Those zeros never advance the silence clock.
2. **Start drafting privately.** On a short pause, a streaming Qwen 3.5 model begins writing an answer. In either adaptive mode, a softer ending can also trigger a draft. The recognizer checks tentative wording again after real quiet. Resumed speech can cancel this work. Each call has its own authenticated llama.cpp process with 8,192 tokens of context. The live model has no response word limit. Very long histories can exhaust context.
3. **Prepare speech.** The [phrase splitter](../../workers/local.py) gives Phonon its first phrase at an early punctuation boundary or after three words. Later chunks can be longer. This gives up some prosody. Listen for the occasional mid-sentence break. Each worker warms up the local engines before admitting the caller. No warm-up audio, prewritten answer or recording is played to cover the delay.
4. **Release or discard.** [LiveKit](../../workers/livekit/local.py) uses preflight transcripts, preemptive generation and speech synthesis inside AgentSession. [Pipecat](../../workers/pipecat/local.py) uses eager transcripts and a speculative inference gate. It can privately render a first phrase while that gate is closed. Only an exact phrase match can reuse the prepared audio. An interruption during playback stops the previous reply.

### Eagerness

| Local setting | Required quiet after a recognized question | After other speech | When drafting may begin |
| --- | ---: | ---: | --- |
| High | 176 ms | 176 ms | 32 ms of quiet |
| Medium | 248 ms | 248 ms | 32 ms of quiet |
| Low | 640 ms | 640 ms | 32 ms of quiet |
| Adaptive fast | 176 ms | 560 ms | Soft ending or at least 16 ms of quiet |
| Adaptive balanced | 248 ms | 560 ms | Soft ending or at least 16 ms of quiet |

The adaptive settings use punctuation predicted by the recognizer. No topic or keyword determines the wait. A request like “explain this” can sound like a statement. A pause inside a question can sound final. Neither a punctuation mark nor a fixed delay guarantees a complete turn. Changing from a fixed setting to adaptive changes when computation starts as well as when speech is released. Compare fixed high, medium and low for the cleanest delay-only contrast. These controls are separate from the [cloud semantic VAD experiments](../../REPORT.md#eagerness-and-time-to-first-audio).

### Why one reply played twice

In the [first Pipecat pilot](pilot-pipecat/pipecat.flac), turn seven had five drafts and a single final transcript. The event stream contained two complete answers. A high-priority cancellation could overtake a queued proposal. The local integration now waits for the language service to acknowledge each proposal and withdrawal in order. It does not wait for a generated token to acknowledge a proposal. The [replay](transfer-adaptive/pipecat.flac) has a single answer. Compare the [pilot record](pilot-pipecat/record.json) and [regression tests](../../tests/test_device.py). The pilot was interrupted before its LiveKit counterpart was saved. Its results remain outside the paired comparisons.

## Which clock counts

In WebRTC a muted, isolated Chromium session supplies recorded speech through the microphone interface. The same AudioWorklet that serves the live demo captures both sides at 48 kHz. The channel going to the room is on the left and the reply reaching the browser is on the right. A physical microphone, speakers, echo in a room and the listener's own device buffers can change a live result.

The telephone route uses authenticated SIP, 8 kHz G.711 µ-law and 20 ms RTP packets. The caller schedules speech on a monotonic clock. It places received audio on the right channel no earlier than packet arrival and no earlier than the end of the preceding packet. It never moves a late reply earlier to compensate for jitter. SIP setup and BYE are verified separately. There is no PSTN, mobile device, carrier or WAN in these measurements.

**A clock check.** The column `browser_interval_excess_ms` compares the time between two requests to play a clip on the host with the time between the clips’ recorded starts. For the last turn it uses the input statistics at hangup and the recording length. That last interval also includes shutdown. Driver scheduling, delivery of audio and the browser’s clock can contribute. We report these differences without adjusting a single score.

On [Pipecat’s last travel question with training](browser-context/pipecat.flac), the host interval exceeded the recording interval by about 1,437 ms. The recognizer first heard “Do you really?” and then the rest of the question. The agent began 1,738 ms before the caller finished. We kept the interruption as a failure. The original evidence cannot tell us where the extra time arose. Later browser replays also log any delivery of a sample block to the page more than 120 ms after the previous block. A late callback alone cannot establish an audio gap.

For both routes the gap in milliseconds is `1000 × (first new reply sample − last caller speech boundary) / sample rate`. The time includes transport, recognition, turn-taking, text generation, speech synthesis and return transport. Overlapping stages must not be added together. Joining a room and loading models happen before the first question.

- The evaluator cross-correlates the reference against the actual caller channel, checks the end independently against the last half second and requires correlation of at least 0.98. An AudioWorklet discontinuity intersecting the scoring interval also invalidates the alignment. Incorrect alignment is retained as uncertain.
- The [onset detector](../../bench/scoring.py) requires sustained energy and rejects isolated clicks. The first new speech region after the caller starts counts, even if it begins too soon. Audio continuing from an interrupted earlier reply does not count as a new onset. See the [caller notes](../../bench/callers/README.md) for the reference marks.
- **In time** means aligned, with a signed gap from zero inclusive to 500 ms exclusive. Exactly 500 ms fails. Percentiles use all measured gaps including negative ones. Missing and uncertain gaps stay in the denominator. The margin column also requires a pass after shifting the endpoint by either sign of 30 ms.
- **Useful in time** additionally requires a single final transcript and a useful reply. A correct fact paired with a misleading assertion fails. A relevant request for missing details or an honest capability limit can pass. A planned interruption counts for timing but cannot earn credit for a complete answer. Follow-up questions and recall after that interruption are graded normally.
- The reviews are AI judgments of final response text, recognized words and selected audio. There was no independent human panel or complete factual audit. A model can produce incorrect information or awkward speech even if the timing passes. [Multi-turn ratings](assessments.csv), [first public run](review.csv) and [public replay](replay-review.csv) bind the reviews to the exact audio by SHA-256. Identical recognized text and answers can share a content judgment. Every gap is remeasured. Public answers tagged incorrect, partial or unverified earn no credit.
- A diagnostic first-text field is populated only for turns with one request and one observed first token. On Pipecat that token is measured before the speculation gate. The last draft’s lead over a single final transcript uses two events from that same worker. Several drafts may have been discarded. These fields cannot be added to the caller’s gap.
- For SIP only, `sip_final_estimate_ms` estimates when the final transcript arrived relative to the caller’s end of speech. The worker and local SIP process read the same Mac monotonic clock. After turn one the SIP test schedules each question 100 ms ahead. Subtracting its starting sample time from that scheduled time gives an estimate of the RTP origin. We use the earliest estimate and report the range across anchors. Callback scheduling adds uncertainty. The browser has a different clock. Neither estimate determines whether a turn passes.

## Reproduce the recordings

Follow the [Mac setup](../../README.md#try-a-real-agent). For the isolated SIP route also follow the SIP build instructions there. Use new output directories and a quiet machine. Run one timed call at a time. Audio and transcripts can vary with packet boundaries, hardware load, model builds and turn detection. No paid provider, telephone number or physical microphone is needed.

```sh
PY=.venv/bin/python
$PY -m bench.device bench/callers/conversation/input.json runs/browser --concise --eagerness balanced
$PY -m bench.device bench/callers/conversation/input.json runs/fixed --concise --eagerness medium
$PY -m bench.device bench/callers/pause/input.json runs/patient --concise --eagerness low
$PY -m bench.device bench/callers/public/input.json runs/independent --separate
$PY -m bench.device bench/callers/public/input.json runs/replay-balanced --separate --concise --eagerness balanced
$PY -m bench.device bench/callers/public/input.json runs/replay-context --separate --concise --eagerness balanced --tuned
$PY -m bench.device bench/callers/public/input.json runs/diagnostic --separate --only 23 --eagerness low
for mode in medium high low adaptive balanced
do
  $PY -m bench.device bench/callers/conversation/input.json "runs/sip-$mode" --sip --concise --eagerness "$mode"
done
```

Use `--worker pipecat livekit` to reverse the framework order. The independent run resets the model and room for each question. Its `--resume` flag can preserve completed independent calls across an interrupted process. For every fresh run the output directory contains the lossless stereo audio, the measured turns and local diagnostic events.

The `--tuned` flag selects the fine-tuned 2B model using the same menu offered to microphone users. For SIP or an explicit model comparison use `--adapter bench/adapter/conversations.gguf` instead. The [training record](../../bench/adapter/transfer.md) includes the choice of checkpoint, deployment rule and additional parcel scenario. A replay of previously seen recordings is a paired comparison. It cannot serve as a fresh independent estimate of performance.

The optional 4B comparison requires `.venv/bin/python scripts/models.py --large`. Add `--large` to a guided run. See the [first adapter](../../bench/adapter/README.md) and [conversation training](../../bench/adapter/transfer.md) for the remaining variants. The direct [model screen](model-screen/README.md) isolates the first streamed text and phrase.

### A caller that chooses its own questions

The [AI caller](../../bench/local_dialogue.py) starts with the goal of planning a planetarium visit. The receptionist receives facts about the show. The caller has a separate language model process and cannot read the receptionist’s transcript. For each follow-up, the test turns the returned audio into 8 kHz µ-law, transcribes those bytes and adds the recognized words to the caller’s own history. Its next question is generated from that history and spoken by the macOS Daniel voice. The [two](guests/livekit.json) [records](guests/pipecat.json) include what it heard and hashes of the audio sent for recognition.

The test driver ends each demonstration after three exchanges. These calls are qualitative examples. Their questions may differ, and the caller may take time to generate its follow-up. The live microphone session can continue beyond three questions. To make new examples, run `.venv/bin/python -m bench.local_dialogue runs/visitors` after the local and SIP setup.

### Separating telephone delay from model delay

The [echo test](../../bench/codec_probe.py) plays all eight travel clips and ten repair café clips through one SIP session. A peer in the same room immediately feeds the received 16 kHz frames back to the caller. This path has no turn detector, language model or speech synthesizer. Cross-correlation between each original and its returned waveform measures the whole echo route, including packet timing, buffering, and the peer’s own capture and playback queues. The agent uses different queues. Subtracting the echo from a call would not give an exact inference time.

The optional second SIP binary changes only the mixer input buffer setting. Its results are separate from the default bridge. For the recognition comparison, decode exactly the same words in clean and received audio. Shift each input by 0, 8, 16 and 24 ms to measure sensitivity to where 32 ms frames fall. Count substitutions, insertions and deletions after lowercasing, removing apostrophes and splitting into alphanumeric words. The four offsets are repeats of the same recordings. They do not represent independent speakers.

The [standard echo](echo-normal/capture.json) took a median 223.5 ms with a 95th percentile of 240.9 ms. The [smaller buffer](echo-shorter/capture.json) measured 198.1 ms at both percentiles. The mixer holds five input frames by default and starts with three. The [test build](../../scripts/build_short_sip.sh) holds three and starts with two. Each echo test used one session with 18 clips and had no missing incoming RTP sequence numbers. A smaller buffer leaves less room for late packets. The comparison does not predict performance under real network jitter.

In the [bridge recognition test](echo-normal/decode.json), clean recordings gave two word edits in 624 reference words. The received recordings gave 13 in 624, with 60 of 72 questions exactly right. No pass came back empty. In two of four offsets the decoder heard “Roan” in place of “Rome” on the identical received audio. The [empty-result retry](echo-normal/recovered.json) did not trigger on any of those passes. A fallback for silence cannot fix a plausible wrong word.

We enabled this fallback after the paired conversation, pause and telephone comparisons. The AI visitor and both public replays use it. The `recognition_retries` column in the scored recordings counts the attempts. The original public set predates the fallback.

```sh
bash scripts/build_short_sip.sh
.venv/bin/python -m bench.codec_probe capture runs/echo-normal
.venv/bin/python -m bench.codec_probe capture runs/echo-shorter --short-buffer
workers/pipecat/.venv/bin/python -m bench.codec_probe decode runs/echo-normal
workers/pipecat/.venv/bin/python -m bench.codec_probe decode runs/echo-normal --recover
.venv/bin/python -m bench.device bench/callers/conversation/input.json runs/phone-shorter --sip --short-buffer --concise --eagerness balanced
```

### Why a clear voice can produce no words

The separate [acoustic screen](../../bench/acoustic_screen.py) takes the same 18 development questions and tests four positions in the recognition frame. It uses a fixed 640 ms pause. Each clip is resampled directly to 16 kHz or passed through an 8 kHz µ-law round trip in memory. This deliberately omits the SIP bridge, room audio codec and packet buffers. The paired results are diagnostic and do not count as live calls.

In [the first experiment](acoustic-extended.json), 18 of the 72 narrowband passes returned an empty final transcript for audible speech. The raw model had 140 word edits in 624 reference words on that route. We compared the original window, several amounts of leading silence, and tiny levels of repeatable noise added only to the decoder’s private copy. The recorded sound and the turn detector’s input were unchanged.

The [retry experiment](acoustic-retry.json) keeps every nonempty draft. If the recognizer finds no words and a pause lasts 96 ms, it can decode the same window once more with eight signed 16-bit counts of noise standard deviation. The extra decode must pass through normal turn confirmation. There were 25 retries, including some on drafts that the caller superseded. All 18 blank final transcripts recovered. The final total was nine word edits in 624, with 65 of 72 questions transcribed exactly after normalization. Neither clean run had a blank, and the two clean word errors were unchanged. These are repeated tests on development clips. Use the [bridge capture](echo-normal/decode.json) and [paired retry](echo-normal/recovered.json) to distinguish this effect from live SIP.

```sh
.venv/bin/python -m bench.acoustic_screen runs/asr-input.npz
workers/pipecat/.venv/bin/python -m bench.acoustic_screen runs/acoustic-extended.json --from-audio runs/asr-input.npz
workers/pipecat/.venv/bin/python -m bench.acoustic_screen runs/acoustic-retry.json --from-audio runs/asr-input.npz --retry
```

### Audit without installing models

Use the regular Python dependencies and run `.venv/bin/python -m pytest -q tests/test_device_results.py`. This reconstructs the timing from each released lossless recording, verifies hashes and caller references, validates the paired comparisons and checks the telephone audio provided to the AI caller. The interactive browser's live timer is an estimate. The published [measurements](measurements.json) and [per-turn rows](turns.csv) use the offline detector.

The results exporter expects the exact scored recordings and their matching review files. It deliberately refuses stale reviews. Reproducing a session with a new recording requires a new content review even if the caller file is identical.
