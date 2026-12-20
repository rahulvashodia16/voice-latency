# How long before the caller hears an answer?

The [processing tier comparison](../tiers/README.md) tests newer OpenAI settings with the same voice pipeline. The original [Python source archive](v23-source.zip) preserves the implementation measured on these pages. The offline verifier checks the archived Python files and the original inputs against the unchanged [hashes](freeze.json).

**Both frameworks beat 500 ms at the median on a ten-turn development conversation. The target did not hold across ordinary questions.** We measured from the caller’s last spoken sound to the first audible reply received by the caller. A useful reply must answer the right question, without a premature start or filler.

| Caller input | Useful replies under 500 ms |
|---|---:|
| Repair café, used during development | 29 of 40 |
| Parcel delivery, reserved for evaluation | 21 of 40 |
| Public questions, reserved for evaluation | 8 of 62 |

Across three separate calls with an autonomous OpenAI caller, two of nine replies started in time without overlap. The agent interrupted once. These calls are scored for timing separately.

[Listen to the calls](Listen.html) · [Review every scored turn](turns.csv) · [See the experiments](Experiments.md) · [Start the cloud agent](../../Start%20Cloud%20Voice%20Lab.command)

## Matched calls

Both agents received the same ten prerecorded questions about a fictional repair café, calculations, corrections, unavailable actions and a change of subject. This was a development conversation. It influenced engineering choices. Answers were newly generated from call audio and the same three background facts. Neither worker had a question list, reference text or timing marks. Both agents stumbled on the question about a lamp and a fan. Turn five lost credit in every call.

| Full recording | Median | p95 | Correct | Correct and under 500 ms |
|---|---:|---:|---:|---:|
| [LiveKit browser](calls/cafe23/livekit.flac) | 402 ms | 675 ms | 9/10 | 8/10 |
| [Pipecat browser](calls/cafe23/pipecat.flac) | 421 ms | 729 ms | 9/10 | 7/10 |
| [LiveKit SIP](calls/cafe23sip/livekit.flac) | 495 ms | 822 ms | 9/10 | 5/10 |
| [Pipecat SIP](calls/cafe23sip/pipecat.flac) | 405 ms | 608 ms | 9/10 | 9/10 |

These are small samples. For ten turns the reported nearest-rank p95 is the slowest turn. LiveKit's SIP median was 494.7 ms. It is close enough to the threshold that a few milliseconds of uncertainty matter. A sensitivity check raising the speech detector from 0.3% to 1% of full scale kept all four medians below 500 ms and retained 29 timely useful answers. Allowing 10 ms of headroom left 28 useful starts below 490 ms. [Full distributions and sensitivity checks](summary.csv)

The two middle observations for LiveKit SIP were 471.5 and 517.875 ms. Removing any one of the five faster turns puts its median above 500 ms. The other three medians remained below 500 ms after dropping any single turn.

## What carried over to new calls?

The [scoring rules](PROTOCOL.md), [code hashes and input manifests](freeze.json) were saved before the following runs. The parcel and public recordings had been used in earlier work with a different system. They were reserved for this version of the three-provider agent. The paired runs used high eagerness, the same code and the same audio. We ran LiveKit first, then Pipecat. Conditions could change between runs.

### Different voice and task

Each worker handled a ten-turn conversation about parcel delivery. It had three fictional business facts and no access to the questions. The caller corrected the parcel weight, asked for an unavailable action and changed topics. Pipecat's median cleared 500 ms on both routes. LiveKit missed on both. **21 of 40 replies** were useful and early enough. A further 12 were useful but late.

| Full recording | Median | p95 | Correct | Correct and under 500 ms |
|---|---:|---:|---:|---:|
| [LiveKit browser](calls/parcel23/livekit.flac) | 604 ms | 833 ms | 9/10 | 4/10 |
| [Pipecat browser](calls/parcel23/pipecat.flac) | 417 ms | 751 ms | 9/10 | 7/10 |
| [LiveKit SIP](calls/parcel23sip/livekit.flac) | 561 ms | 816 ms | 6/10 | 4/10 |
| [Pipecat SIP](calls/parcel23sip/pipecat.flac) | 494 ms | 686 ms | 9/10 | 6/10 |

Both SIP trials heard “wave five” in the weight correction and failed to answer whether the parcel qualified. Each browser agent echoed a question about the closing time before explaining it had no hours. Those openings earned no credit. In the SIP runs, Pipecat remembered the corrected weight later in the call. LiveKit asked for it again.

### 31 public questions in independent calls

Each [English recording](../../bench/callers/README.md#public-audio-attribution) went through a fresh browser session on each framework. No background notes were supplied. Time to set up a connection is separate from the speech gap. These clips include natural pauses, variable audio quality and two different recordings of “What time is it?” The reference marks estimate the last spoken sound from the original spectrograms. The source does not establish who spoke each clip.

| Browser worker | Median | p95 | Correct | Correct and under 500 ms |
|---|---:|---:|---:|---:|
| LiveKit | 634.7 ms | 916.3 ms | 28/31 | 4/31 |
| Pipecat | 649.0 ms | 907.7 ms | 28/31 | 4/31 |

We counted all 62 attempts. Across both frameworks, 56 were responsive and correct, and **8 met both tests**. Pooling the parcel and public calls gives a **621.2 ms median and 849.3 ms p95**. Of 102 reserved attempts, 89 were correct and 30 started below 500 ms. One of those 30 failed the content check, leaving **29 useful starts under 500 ms**. The same questions were repeated across workers and routes. These counts describe this sample.

Asking for the city, product or location can be a useful clarification. Saying that the agent lacks live access is appropriate for unavailable personal data. A clarification about a different subject earns no credit. On LiveKit, “origami” became “autogamy” and the response was about flowers. “Memory” became “member.” Both were wrong and late. [Listen to the origami example](calls/public23/livekit-23.flac)

The LiveKit logs contain the correct words “origami” and “memory” in alternative transcripts. The primary recognizer settled on the wrong words. By contrast, none of the logged alternatives in either framework captured “Turing” on question 12. The first kind of error leaves room for better selection. The second would need better recognition or a contextual correction. Accepting a plausible alternative automatically would also risk changing numbers or losing a correction.

The first clock question took [2,073 ms on LiveKit](calls/public23/livekit-20.flac) and [2,255 ms on Pipecat](calls/public23/pipecat-20.flac). Both logs show that the pause check treated the caller as continuing after an apparent end. The agent discarded a draft and started again. The same words in a [different LiveKit recording](calls/public23/livekit-31.flac) took 916 ms. All are included.

This comparison changes the type of question, speaker audio and session history together. It cannot tell us how much of the slowdown each factor caused. A single run per framework is also too small to claim that either one is generally faster.

## What happened when the caller picked the topic?

For each framework a separate OpenAI Realtime caller chose a hobby, asked for help and heard the actual PCMU audio before asking each follow-up. The agent used GPT-6 Luna for its own responses. Both callers used authenticated SIP over loopback. No microphone was recorded. These calls are different conversations and unsuitable for ranking the two frameworks against each other.

- [LiveKit, balcony tomatoes](calls/visitor/livekit23/call.wav). All three replies came after the full question. The waits were **581, 901 and 1,101 ms**. The caller asked about the breeze and growing stronger stems after the first answer.
- [Pipecat, spoon carving](calls/visitor/pipecat23/call.wav). The first and last replies took **451 and 459 ms**. The agent heard a complete question about sandpaper, but the caller continued after 721 ms of silence. The first attempt to answer began 1,936 ms before the end of the complete turn. A short “Start…” was audible, then the agent stopped and replied again. The call failed the no-overlap check and the middle turn earns no credit.

- [Pipecat, second call about sourdough](calls/visitor/pipecat24/call.wav). We placed one additional call after the interruption with the same worker, prompt and settings. The caller chose a different subject. It asked about winter baking, then followed up on the agent's suggested flour blend. The agent completed all three replies without overlap in **975, 721 and 628 ms**. The recognizer missed a trailing “Any tips?” and heard “flower” for “flour,” but the answers addressed the caller's questions. The whole exchange ran beyond the earlier 35-second cutoff.

Across the three interactive calls, two of nine attempts started within the target without overlap. All three source recordings and the interruption remain available. These are timing checks with an autonomous speaker. They are separate from the paired correctness review.

A system that always speaks by 500 ms cannot know at that point whether a caller will add another clause after a longer pause. The application waits longer on likely unfinished thoughts. That can also make genuine requests slower. The recordings preserve both effects.

## What the clock means

Measure from the last marked speech sample in the caller channel to the first new voiced region in the returned channel. Both are recorded together. The browser uses the AudioWorklet clock. The SIP caller measures PCMU playout. These are digital caller measurements. Physical loudspeaker and room delays, a public carrier, a real phone number and PSTN routing are outside the test. The SIP bridge used a reduced buffer on loopback. Live microphone estimates shown on screen do not decide the score.

The [overview](summary.csv) gives the acoustic median and nearest-rank percentiles for aligned, nonnegative observations. Hits use a strict cutoff before 500 ms and require a useful answer. An early interruption, bad alignment, missing answer or wrong response is a miss even when later words were right. A second Deepgram transcription pass checked the received audio. The review compared that text to the source question, available facts and worker output. This can miss pronunciation issues. Grades were assigned by the coding assistant and are open to review.

The [development log](development.csv) covers 375 earlier turn attempts. Six blank rows identify starts with no retained measurement. The initial LiveKit pilot activated bundled Silero by default and was stopped. A Pipecat input experiment timed out and four other Pipecat trials reported service failures. All six and the older timing trials are excluded from headline results. Earlier AI calls also exposed a caller-generation failure, six answers to three questions and a premature reply during the woodworking example. These failures informed the pause and playback checks.

### When could the agent prepare a reply?

When a sufficiently complete transcript arrived early, the agent could do more work before Deepgram declared the turn finished. In the first row below, 16 of the 40 responses already had the first spoken phrase in memory at that point. In the others, it sometimes took several hundred more milliseconds.

| Calls, both workers | Matching request started ahead of the end signal | OpenAI first text | ElevenLabs first playable samples | First phrase prepared before the end signal | Delay from end signal to worker speech |
|---|---:|---:|---:|---:|---:|
| Repair café | 326 ms | 271 ms | 163 ms | 16/40 | 80 ms |
| Parcel | 271 ms | 270 ms | 164 ms | 12/40 | 141 ms |
| Public questions | 239 ms | 281 ms | 173 ms | 2/62 | 309 ms |

These are [diagnostic medians](stages.csv) measured within each worker. The end signal is the last Flux end event for the turn. Lead time is relative to the earliest OpenAI request matching the confirmed words. Text time uses the first matching token to arrive across racing requests. Voice time uses the first released phrase, which can have been generated earlier that turn. The intervals overlap and omit some transport. The end-to-end scores use the independent stereo recordings.

We calibrated the two browser channels [before](calibration-before.json) and [after](calibration-after.json) the public calls with known signals. Both checks recovered the scheduled gaps, including 499, 500 and 501 ms. Only 499 was a hit among those three. This tests the clock. It cannot remove uncertainty about the true end of natural speech.

## Run the agent

On the configured Mac, double-click [Start Cloud Voice Lab.command](../../Start%20Cloud%20Voice%20Lab.command). Chrome opens the local page on port 8791. Pick **LiveKit** or **Pipecat**, leave **High** selected for the fastest test and use headphones. The call starts only when you click **Start call** and allow microphone access. Save the recording before another call. Use **End call** when done and Ctrl+C in Terminal to shut down the server.

Try an ordinary question, a correction and a follow-up. You can put a few facts about an imaginary business in the optional notes. Leave the notes empty for general conversation. No fixed receptionist knowledge, prepared greeting, answer bank or microphone timer is required. After a warning, two minutes of inactivity ends the call. The app allows one conversation at a time. It has no calendar or web tools.

### Another machine

The [main setup guide](../../README.md#run-locally) covers Python 3.12, uv, Node, Make and LiveKit Server. Standard setup installs the two framework environments and builds the client. Supply `DEEPGRAM_API_KEY`, `OPENAI_API_KEY` and `ELEVENLABS_API_KEY` through the environment. The OpenAI credential used here came from the user's Codex Three profile. A local helper loads it only on the configured Mac. No private configuration is part of the recordings.

```sh
make setup
make build
.venv/bin/python -m control.app --cloud --port 8791
```

Open [the local demo](http://127.0.0.1:8791/#live) in Chrome. Use the `--cloud` option for this implementation. Older study modes in the main project are separate.

### Offline verification

From the project root after setup, run the commands below. The first recomputes the timing from the saved stereo files and verifies input alignment, worker, provider settings, transcript release order, recording hashes, audit audio and the full list of turns for both workers. It checks the interactive callers' received telephone audio against the bytes sent back for their follow-up questions. Content grades in [turns.csv](turns.csv) remain review judgments. The verifier does not call a model.

```sh
.venv/bin/python -m bench.cloud_score
.venv/bin/python -m pytest -q tests/test_cloud.py tests/test_budget.py tests/test_dialogue.py
```

The test run covered 110 checks of the cloud agent, shared controls, timing and budget, plus seven browser and room tests and four SIP tests. The release test recomputes the timing from all 282 scored turns and compares it with [summary.csv](summary.csv). A separate playback check loaded and started each of the 93 recordings in isolated Chromium with no network requests. The cloud page offered both workers and waited for an explicit start.

The repository also contains earlier on-device experiments. Thirteen checks of old recordings, reviews and dashboards failed because those artifacts were missing or inconsistent with their tests. The earlier standalone player also failed its expected call list. We left those historical files unchanged and skipped the optional native tagger test to avoid running a local model. The current [cloud player](Listen.html) reads its own recordings.

### New paid runs

Use new output directories. Each run spends provider credit. Always run timed calls one at a time. These examples use prerecorded input through a virtual microphone in isolated Chromium. Only the agent's answer is generated during the call. The public command starts a new session for each input. The optional `--audit` step transcribes the remote track using Deepgram Nova-3. Without that flag `cloud_review` is offline.

```sh
.venv/bin/python -m bench.device bench/callers/transfer/input.json runs/check-web --cloud --pcm --eagerness high
.venv/bin/python -m bench.device bench/callers/parcel/input.json runs/check-parcel --cloud --pcm --eagerness high
.venv/bin/python -m bench.device bench/callers/public/input.json runs/check-public --cloud --pcm --separate --eagerness high
.venv/bin/python -m bench.cloud_review bench/callers/transfer/input.json runs/check-web/{livekit,pipecat}.json --audit
```

Use an unused numeric suffix for every interactive AI caller. For SIP, first install the [bridge prerequisites](../../README.md#test-telephony-without-a-number). The second build uses a source overlay on the pinned LiveKit SIP version. It retains authenticated SIP and 20 ms PCMU packets. It sends decoded input to the worker in 10 ms messages and lets the mixer start with one frame while retaining room for three. It binds to loopback. These settings are intended for this lab. A carrier leg would require a separate test.

```sh
bash scripts/build_sip.sh
bash scripts/build_short_sip.sh --pcm
.venv/bin/python -m bench.device bench/callers/transfer/input.json runs/check-sip --cloud --pcm --sip --short-buffer --eagerness high
.venv/bin/python -m bench.dialogue --paid --cloud --suffix 101
```

Change `--eagerness` to `medium` or `low` for the pause comparison. Switch to `--strategy final` or `--strategy text` for controls. Repeated runs will differ. Earlier experiments used older engine revisions as indicated by the source hashes.

## How the audio moves

1. A LiveKit room carries 10 ms mono PCM microphone packets, numbered so a missing packet is detectable. A peer handshake prevents losing the start of a question. The SIP test first decodes the inbound telephone audio. Pipecat and LiveKit Agents each use their own input, conversation and voice output adapters.
2. Deepgram Flux receives live microphone audio. A multilingual stream confirms what the caller asked. Two additional Deepgram streams, one English and one multilingual, can only suggest private drafts. An amplitude check and a cloud completion check help decide when a pause is safe. The Mac checks signal levels and elapsed time. The two workers block ONNX model sessions.
3. OpenAI GPT-6 Luna writes a fresh answer on a persistent WebSocket. It can start on a partial transcript. For a likely ending, a second request can race the first. The losing answer cannot supply a later sentence of the chosen reply.
4. ElevenLabs Flash v2.5 prepares whole phrases in memory. Before speech leaves the worker, the primary transcript must match the request that produced the chosen answer after case, whitespace and terminal punctuation normalization. Audio from a different draft can be used only for an identical phrase independently generated for the accepted request. Interruption clears the current private audio. No bank of questions or previously recorded replies is consulted.
5. An ordinary LiveKit audio track carries the response back to the browser or SIP bridge. The **recorded caller clock** measures the gap, including delivery. The app's live display estimates the gap and can differ, particularly with background noise.

The [engineering notes](Experiments.md) include the model screens, tradeoffs and early failures. The [prewritten scoring plan](PROTOCOL.md) and the [input attribution](../../bench/callers/README.md) explain what the samples can support.

## What the runs cost

The Mac keeps a separate [spending guard](../../control/budget.py) for this study. It records an allowance before each paid request. These figures are cumulative reservations for the additional budget, including exploratory requests, canceled drafts, failures, independent transcriptions and AI callers. They are estimates. We do not have an itemized invoice for these shared keys. Individual contracts and actual token usage can change the billed amount.

| Provider | Reserved | Additional ceiling | Unreserved |
|---|---:|---:|---:|
| Deepgram | $13.32 | $30 | $16.68 |
| OpenAI via Codex Three | $17.50 | $50 | $32.50 |
| ElevenLabs | $28.07 | $30 | $1.93 |

The release agent reserves $0.02 per started Deepgram stream minute and $0.18 per thousand ElevenLabs text units, adding two characters per synthesis request. GPT-6 Luna requests reserve against the size of the serialized input and the output cap. The interactive caller has a separate OpenAI allowance. The meter does not refund failed attempts.

For the 40 repair café turns, the workers started 453 answer drafts and submitted 9,234 speech units to release 2,394. Earlier audio costs extra. A new call draws on the remaining allowance. The ledger persists across restarts on this Mac. At a limit the app can end the call with an explanation. It will not automatically raise a ceiling. The offline player needs no provider credit.
