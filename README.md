# Half Second

## Visitor desk demo

[Start the local demo](Start%20Interview%20Demo.command) · [Watch the live call](results/interview/Live-demo.mp4) · [Open the six slides](results/interview/Half-Second.pptx) · [Listen to each turn](results/interview/Listen.html) · [Read the results and demo guide](results/interview/README.md)

The on-device LiveKit and Pipecat agents gave **38 useful replies under 500 ms in 40 attempts**. Two synthetic callers asked 20 new visitor questions, each played once per framework. Median end-of-speech to first audible reply was **328 ms** and p95 was **347 ms**. Both workers gave the wrong opening time on the same question. These measurements cover a narrow task in Chromium on this Mac.

Double-click **Start Interview Demo.command** on the configured Mac. Enter your own facts in **Call context** and start a call. Use **Low**, **Medium**, **High** or **Adaptive** without reconnecting. Interrupt a reply to test recovery. The launcher selects the existing conversation adapter and adaptive fast pauses. It uses local models and requires no API keys.

## What works today

**Useful replies in under 500 ms are possible on this Mac. They are still uncommon on fresh human questions.** On each of two independent sets, the experimental three-provider strategy got 2 of 48 attempts right within the deadline. The first set also included the earlier policy, which achieved 3 of 48. Every offered question counts, including silence and setup failures. These are tests with recorded human questions played through Chromium and scored by AI listeners.

**[Current engineering results](results/engineering/README.md) · [Listen to the first comparison](results/engineering/speaker/Listen.html) · [Listen to the second](results/engineering/heldout/Listen.html) · [Measurement rules](results/engineering/ELIGIBILITY.md)**

### Trying the experimental agent on this Mac

Double-click [Start Assisted Voice Lab.command](Start%20Assisted%20Voice%20Lab.command) or run `make assisted` and open [the local call page](http://127.0.0.1:8792/#live). Use headphones, select LiveKit or Pipecat, click **Start call**, and allow the microphone. End the call when finished. Use the linked recording pages to compare voices without spending money.

This launcher uses Deepgram Flux for the final words, a private local Parakeet v2 preview, OpenAI for responses and ElevenLabs Flash for speech. A blank local reading may be retried on a separate copy of the audio. Check the [recognition](results/engineering/RECOGNITION.md), [answering](results/engineering/GENERATION.md) and [reliability](results/engineering/RELIABILITY.md) reports for limitations and optional experiments. The independent studies used a frozen earlier build. Later fixes have their own tests.

A live call sends microphone audio to recognition and may send conversation text and call notes to the model and generated speech text to the voice provider. Each can consume credit. Keep the API keys private in the local `.env` file. See [spending controls](results/engineering/COSTS.md). The ordinary cloud launcher remains available.

## Earlier cloud trials with three providers

[Compare OpenAI processing tiers](results/tiers/README.md) · [Play the matched calls](results/tiers/Listen.html)

We tested GPT-6 Luna on Standard and Fast and GPT-6.2 Sol and Astra on Standard, Fast and Ultrafast. On the same ten-turn browser conversation, Luna Standard delivered 12 of 20 correct replies within half a second across the two frameworks. Astra Ultrafast answered all 20 correctly and reached the target once. The cloud launcher keeps Luna Standard as the default.

**[Open the cloud study](results/cloud/README.md) · [Listen to the calls](results/cloud/Listen.html) · [Compare the experiments](results/cloud/Experiments.md)**

This earlier agent uses Deepgram Flux, OpenAI GPT-6 Luna and ElevenLabs Flash v2.5. LiveKit Agents and Pipecat run in separate workers. Each starts with a blank conversation. The Mac runs the room, timing checks and audio transport. All model inference happens at the three providers.

On the repair café development calls, the four medians ranged from 402 to 495 ms. In the two reserved evaluations, **29 of 102** responses were both useful and under 500 ms. The [recordings and per-turn results](results/cloud/README.md#what-carried-over-to-new-calls) show where the early preparation helped and where it failed.

On the configured Mac, double-click [Start Cloud Voice Lab.command](Start%20Cloud%20Voice%20Lab.command), choose a worker and click **Start call**. Use headphones. Starting a call sends audio, text and any notes to the providers and consumes credit. The offline recordings need no account. For setup on another machine and the spending limits, see the [cloud run instructions](results/cloud/README.md#run-the-agent).

## Earlier experiments

A live voice demo and a reproducible comparison of LiveKit Agents and Pipecat. Both agents use the same local LiveKit room server. Each conversation starts with a blank history. The on-device version runs speech recognition, text generation and synthesis on an Apple silicon Mac. The cloud version reproduces the original provider experiments.

[Watch the walkthrough](results/Walkthrough.mp4) · [Browser calls](results/Browser-Calls.mp4) · [AI-to-AI phone calls](results/Local-Calls.mp4) · [Slides](results/On-device.pdf) · [Results and limitations](results/on-device/README.md) · [Interactive audio](results/Listen.html)

### Earlier on-device measurements

On an M4 Mac, the model trained on conversations started **56 of 62** replies in under 500 ms when both frameworks heard the same 31 public English recordings. The medians were **424 ms with LiveKit** and **435 ms with Pipecat**. Only **29 of 62** replies were also useful. The original 2B model with balanced pauses started 53 of 62 replies in time and 14 were also useful. [See the measurements, reviews and audio](results/on-device/README.md#public-recordings-of-ordinary-questions).

On a separate travel conversation the original model started 16 of 16 replies in time and 10 were also useful. The same questions over local SIP produced 13 timely starts and seven useful replies in time. The earlier cloud version had zero timely starts in two comparable browser calls. These samples demonstrate sub-500 ms speech on both frameworks. They do not guarantee it on every turn.

**Try it without a key.** After [setup](#try-a-real-agent), double-click [Start Local Voice Lab.command](Start%20Local%20Voice%20Lab.command) or run `make local`. Click **Start call** when you are ready. The local agent hears microphone audio and can use notes you choose to supply. It starts without example conversations, benchmark prompts or an answer lookup. The experiment driver supplies recorded caller audio to that same interface.

## Explore the recordings

Download [Listen.html](results/Listen.html) and open it locally in Chrome. No account or installation is needed. The stereo caller is on the left and the agent on the right. The page embeds compressed listening copies. Published timings use the original lossless files.

1. In **Results**, compare the same public question on both frameworks. The final two digits of each trial ID match. The screen shows what the agent heard and the reason for the content rating.
2. In **Recordings**, select **On this Mac · Adaptive balanced**. Play from turn five to hear the change of destination, the caller interrupting an explanation and the follow-up.
3. Select **Hesitations · medium** and **Agent only**. On Pipecat turn three, listen for the false start before the agent eventually says green. Switch to **Both voices** and **Hesitations · low** to hear the extra wait.
4. Compare the **Local SIP** settings on the same eight questions. Choose **AI caller · On-device SIP** for unscripted follow-ups. The caller generates a new question from the reply audio. Its goal is a planetarium visit. There is no public phone connection.

## Earlier cloud comparison

[Watch the cloud AI calls](results/AI-Calls.mp4) · [Download captions](results/AI-Calls.srt) · [Watch the original study](results/Demo.mp4) · [Original slides](results/Findings.pdf) · [Full cloud study](REPORT.md)

**Try the live demo.** [Run it on your Mac](#try-a-real-agent) or open [Listen.html](results/Listen.html) and choose **Recordings**. In the earlier cloud trial, [LiveKit](results/live-demo/livekit.flac) and [Pipecat](results/live-demo/pipecat.flac) handled eight turns, including a change of destination and an interruption. Median waits were 1,572 and 1,284 ms. No cloud reply beat 500 ms in those calls. [See the cloud retest](REPORT.md#live-demo-retest).

**Hear the phone calls.** A voice model called each agent over local SIP. It asked for an appointment and heard the telephone audio before deciding what to ask next. [LiveKit](results/audio/dialogue/livekit.wav) and [Pipecat](results/audio/dialogue/pipecat.wav) each handled three questions in a continuous call. These synthetic conversations are separate from the scored trials.

### Cloud results

| Test | LiveKit median | Pipecat median | Correct under 500 ms |
| --- | ---: | ---: | ---: |
| Mixed questions, settings chosen in advance | 1,871 ms | 1,928 ms | 0/240 |
| Same questions after tuning, one replay each | **1,483 ms** | **1,571.5 ms** | 0/48 |
| Longer questions, original G fast path on WebRTC | **422 ms** | 700 ms | LiveKit 6/12 · Pipecat 3/12 |
| Same questions, G on local SIP | 704.5 ms | 550.5 ms | LiveKit 3/12 · Pipecat 3/12 |
| Same questions, shorter prompt and priority processing on SIP (G5) | 631.5 ms | 900.5 ms | LiveKit 4/12 · Pipecat 1/12 |
| Six mixed questions, general draft on SIP (H5) | 1,410.5 ms | 1,857.5 ms | 0/12 |

Medians use valid replies. The pass count includes every attempt. The model could prepare a fresh answer while the caller was still speaking. All nine fast WebRTC validation replies were to office-hours questions. Both agents spoke too soon once in that test. The [report](REPORT.md) explains the failures and how the recordings were scored.

**Eagerness on SIP.** In 72 separate calls with OpenAI Realtime through LiveKit, median time to first audio was 1,941 ms on low, 1,915 ms on medium and 1,970 ms on high. Medium returned 24 valid answers in 24 calls. High did not consistently reduce the wait.

### Listen to the cloud trials

Use the experiment selector under **Results** in [Listen.html](results/Listen.html).

1. Start with **Held-out test**. The bars show wait times for valid answers. The pass counter includes every attempt.
2. In **Turn detection**, select **T038** and **T037** for the same correction, then **T020** to hear a premature reply. **T071** demonstrates a simple closing-time question.
3. In **Longer questions**, play **X024** for a LiveKit reply in 389 ms and **X040** for a Pipecat reply in 422 ms. In **New questions**, compare **V024** (60 ms) with **V007** (137 ms early) and **V008** (two replies).
4. Try **Realtime eagerness** for the low, medium and high settings. In **Telephony lab**, compare **G003** (a complete SIP answer) with **G023** (a fragment after a pause).
5. In **Eagerness on SIP**, compare R001, R002 and R003. In **Fast path on SIP**, compare S005 with S006. In **Faster drafts on SIP**, listen to K024 (138 ms) and K021 (1,327 ms early). **General draft** covers all six kinds of question.
6. Choose **Recordings**. Compare **Cloud providers** with **On this Mac**. Switch to **AI caller · Cloud SIP** for the appointment calls. Select any turn to jump to its recording.
7. Listen to [I01](results/audio/I01.wav) and [I02](results/audio/I02.wav) to hear how each agent handled a deliberate interruption.

The primary measure is the gap from the last voiced caller sample to the first voiced sample of a relevant reply in the caller's audio graph. Both channels use the same clock. The threshold is strict. A correct answer at 499 ms passes. A 500 ms answer, overlap, timeout or duplicate fails. Physical speaker and mobile carrier delay are outside this measurement.

## Run locally

Tested on Apple silicon with Python 3.12.6, uv 0.7.19, Node 22.22, npm 11.16, LiveKit Server 1.14.1, LiveKit JS 2.26.3 and Chromium Headless Shell 159.0.8154.6. Run commands in the project root. Use a dedicated project directory because setup synchronizes its three virtual environments and replaces the client's installed packages.

For the web app with saved results only, install uv, Node and Make, then run the following.

```sh
bash scripts/setup.sh --review
make review
```

Open [127.0.0.1:8787](http://127.0.0.1:8787). Ctrl+C stops the server. For calls, install [livekit-server](https://github.com/livekit/livekit/releases/tag/v1.14.1) on your PATH or export `LIVEKIT_SERVER` with its absolute path. Setup installs Playwright's isolated Chromium shell unless `CHROMIUM_PATH` points to an existing compatible executable.

```sh
make setup
make check
make cold
```

These checks use no paid services. They exercise the clock, a two-way WebRTC call, room isolation and rejoin, the UI with a generated microphone signal, saved recordings and a timed phone gateway. `make cold` measures new Python worker processes. Use `make test WORKERS=5` for the independent test suite alone. Media checks run serially.

After `make setup-local`, use `make local-report` to regenerate the on-device slides, narrated walkthrough, browser and phone videos and offline player from published measurements. This requires isolated Chromium, FFmpeg and FFprobe. The narration runs locally with Phonon. Captions are included for the [walkthrough](results/Walkthrough.srt), [browser calls](results/Browser-Calls.srt) and [phone calls](results/Local-Calls.srt). The [measurement protocol](results/on-device/Methods.md) covers the caller files and audit commands.

### Try a real agent

**On this Mac** runs offline after setup. Install `llama.cpp` as well as the tools above. Run `make setup-local` in place of `make setup` to include the local speech packages and download about 1.45 GB of checksum-verified models. Re-run it if a regular setup removes those packages.

```sh
brew install llama.cpp
make setup-local
make local
```

Open [the on-device demo](http://127.0.0.1:8788/#live) in Chrome. Plug in headphones, select a framework and click **Start call**. Allow the mic, wait for **Listening**, and ask something original in English. Try a follow-up or change your mind. Use **Low** if you often pause mid-sentence. Hang up to play or save the stereo WAV. Starting another call clears the previous download.

After setup you can also double-click [Start Local Voice Lab.command](Start%20Local%20Voice%20Lab.command). The default is **Original 2B** with balanced pauses. Switch to **Fine-tuned 2B** before a call to try the model trained on separate conversations. It handled more corrections in the development tests, but one call cut the caller off. See [what training changed](bench/adapter/transfer.md#what-changed-on-calls).

Parakeet transcribes the caller. Qwen 3.5 2B generates the reply. Phonon turns that text into speech. The model reads the current conversation and any optional notes you supply. It has no booking tools, private account data or live search. Its small size makes wrong answers and memory errors possible. The local server accepts only microphone calls, skips billing, and starts a fresh language model process for each call. Audio and text stay on the Mac. The live gap indicator estimates from the mic and return levels. Echo and room noise can move that estimate.

### Try the cloud providers

Set `DEEPGRAM_API_KEY`, `OPENAI_API_KEY` and `ELEVENLABS_API_KEY` in the shell. If you use a private file, copy [.env.example](.env.example) to `.env`, fill in the three values and load it with `set -a`, `source .env`, then `set +a`. The app never reads a credentials file automatically. OpenAI Realtime alone needs only the OpenAI key.

```sh
make live
```

Open [Live demo](http://127.0.0.1:8787/#live) in Chrome, choose LiveKit or Pipecat, wear headphones and click **Start call**. The browser requests microphone permission before any provider call. Wait for **Listening**, then talk normally. Interrupt, correct a detail, ask about a different subject and return to the first one. End the call with **End call**. You can play or download the stereo WAV before calling again or changing modes. Microphone calls leave timing blank because there is no labeled end of speech.

**Live demo** starts a new conversation without a script or appointment schedule. The optional **Call context** box can supply a business name, hours or policies. Clear it when switching scenarios. The assistant can reason from those facts and answer general questions. It has no live calendar or booking access. LiveKit and Pipecat use Deepgram Flux, GPT-5.4 nano and ElevenLabs Flash. A tentative answer can start privately on a complete-looking phrase. Speech waits for turn confirmation. A correction can cancel that work. OpenAI Realtime is a separate speech-to-speech comparison with its own eagerness control and agent-only transcript.

**[Benchmark](http://127.0.0.1:8787/#benchmark)** plays a recorded question against a fixed fictional receptionist. It keeps the study's short answers, history and time limits. The server measures the gap from the labeled end of the question to the first audible response in the browser recording. Listen for correctness. **Results** and **[Recordings](http://127.0.0.1:8787/#replays)** play saved evidence without incurring provider charges.

**Usage and privacy.** The web app allows one call at a time. Live calls have no benchmark deadline or word limit. Two minutes without speech ends the call after a warning. Losing the browser heartbeat for 20 seconds also releases the session. Both live and recorded trials on the `--paid` server use paid services. The app checks ElevenLabs credit before a three-stage cloud call when the key permits it. A confirmed empty balance without overages blocks startup. Low or unverifiable credit shows a warning. Provider failures can still interrupt a call. The UI reports the reason and keeps the captured audio available when possible.

Speech, transcripts and any context go to the selected providers. Use consented inputs. The local usage log (`.local/interactive.jsonl`) records session duration, request counts, reported tokens and speech characters, without conversation text. Use the provider invoices for actual charges. The server binds to loopback and issues two-minute room admission tokens. Keep `.local/`, `.env` and private diagnostics out of shared files. Do not expose this server to the internet.

### Reproduce the study

The commands below spend API credits. Run them one at a time in a fresh working copy if you want new results. Preserve the enclosed evidence in a separate directory. Provider responses and network conditions vary.

```sh
# First scheduled pair, Pipecat then LiveKit, kept separate from the study
.venv/bin/python -m bench.run screen --first 1 --last 2 --name smoke --paid

# Development, independent Realtime control and sealed comparison
make screen
make realtime
make freeze
make confirm

# Separate follow-up experiments and deliberate interruptions
make extensions
make interrupt
```

`bench/plan.csv` is the original seeded 396-turn schedule. The freeze step reads screening results alone. It will reject a changed winner if a decision already exists. Repeat the same command to continue an interrupted run. Existing attempts, including failures, remain in place. A changed recorded configuration or three consecutive silent or failed attempts stops the run. The matched short runs use fresh rooms and reset history. Each worker process stays loaded between its turns.

**Command-line study limits.** The research commands use `control/budget.py` to reserve funds in `.local/spending.sqlite` before each paid trial, including failed attempts. The interactive web app keeps a separate usage log. The original three-stage runner reserves 2¢ for recognition, 2¢ for the language model and 4¢ for synthesis. Realtime reserves 25¢ for OpenAI. Narration reserves 6¢ per new segment. Reservations are never released. New reservations stop before reaching $30 Deepgram, $30 ElevenLabs or $50 OpenAI. The cascade caps each session at 35 seconds, five generation starts and 240 synthesized characters. The Realtime limit is 25 seconds. These are conservative local controls. Invoices, activity from other machines and account-specific rates are outside this ledger. Keep the ledger when rerunning a study with the same budget.

### Test telephony without a number

Pick one paid phone experiment in a fresh run. Both commands write `runs/phone`. The full experiment requires Redis, Go 1.26.8 or later, a C compiler, pkg-config, Opus, opusfile and libsoxr. Redis is launched on an ephemeral local port. The [SIP build](scripts/build_sip.sh) pins LiveKit SIP v1.29.0 and restricts its RTP socket to loopback.

```sh
bash scripts/build_sip.sh
make sip-check    # free authenticated SIP call, two-way audio and hangup
make sip-phone    # paid, 160 trials including the three WebSocket controls
```

For the WebSocket-only study use `make phone` instead. It runs 120 trials. The free timed control is `.venv/bin/python -m bench.phone`. The simulation uses the media format and framing of a bidirectional phone stream. No Twilio account is contacted and no external number is dialed.

### Reproduce the follow-up

These commands spend credits. Run each independently from the project root. The SIP commands and the AI caller require the local bridge above. The AI caller has no microphone or speaker input, and both sides use paid models. It sends the receptionist’s received PCMU audio to OpenAI. The local SIP client can only dial the test bridge.

```sh
.venv/bin/python -m bench.model_race --paid
.venv/bin/python -m bench.model_race --stage compact --paid
.venv/bin/python -m bench.model_race --stage paired --paid
.venv/bin/python -m bench.followup mixed --paid
.venv/bin/python -m bench.followup sip_mixed --paid
.venv/bin/python -m bench.followup sip_eagerness --paid
.venv/bin/python -m bench.followup sip_fast --paid
.venv/bin/python -m bench.followup sip_priority --paid
.venv/bin/python -m bench.dialogue --paid
```

The command-line follow-up trials and AI-to-AI conversations reserve speech in 60-character blocks at 1¢ per block, pooled across metered calls. The ledger checks each outbound text payload before sending, including canceled work and initialization spaces. The single-turn chat comparisons reserve 2¢ per request. A separate 25¢ reservation covers each AI caller. The caller closes its model connection within 25 seconds. The desk can finish speaking over SIP after it closes.

### Experiment key

| Mode | Change |
| --- | --- |
| A | Native three-stage pipeline with a final confidence of 0.70 and prediction disabled |
| B1 / B2 | Start preparing text at confidence 0.60 or 0.40 while keeping 0.70 for confirmation |
| C1 / C2 | Commit at 0.50 or 0.90 with prediction disabled |
| D | Direct OpenAI Realtime speech with low, medium or high semantic eagerness |
| E | LiveKit B2 with early voice synthesis enabled |
| N / F | Normalize office-hours questions on both sides. F prepares a new answer when the intent is clear in partial speech. Both wait for a final transcript. |
| G | Add a pause check and tolerate temporary recognition errors. When the rule detects a pause it can ask Flux to finalize early. |
| G5 | Keep G’s turn logic, request priority processing and ask for brief answers with digits and terminal punctuation. |
| H / H5 | Draft a reply when partial speech ends in sentence punctuation. Require the same final words before using it. Both request priority processing and keep final confidence at 0.70. H allows seven words for conversations. H5 asks for five words and digits in the replay. |

Use **G** with a longer recording such as `fresh-01`. The G experiment never looks at clip identifiers, expected answers or the recorded speech boundary. The rule is [implemented here](workers/endpoint.py). Do not use it to authorize a real-world action.

## Inspect or regenerate the evidence

The **source archive** includes the app, fixed input WAVs, review samples, measurements, presentation and tests. For a full offline rescore, extract **Recordings.zip** beside the source archive into the same parent. It adds `voice-latency/runs/`. Use a fresh directory to avoid mixing studies. Setup in review mode is sufficient for rescoring. Install FFmpeg with MP3 and H.264 support for the offline player and video. The slide renderer also uses Chromium.

```sh
make export
.venv/bin/python -m playwright install chromium --only-shell  # if needed
make slides
.venv/bin/python -m presentation.calls  # requires the two exported conversations
```

The original `Demo.mp4` narrates the first 20 slides. Pages 21–26 cover the follow-up. `AI-Calls.mp4` plays the two continuous conversations with English captions and waveforms. To record a **new paid voice-over** for the original study after rendering slides, set `ELEVENLABS_API_KEY` and run `make video`. The narration script is specific to this study. Update it and the example commentary in `presentation/deck.py` if you collect new results.

| Evidence | What to inspect |
| --- | --- |
| [Attempts](results/attempts.csv) | One row per planned attempt with caller frames, times, text, flags, usage and file hashes |
| [Live demo turns](results/live-demo/calls.json) and [long pause](results/live-demo/pause.flac) | Continuous browser calls, turn times and recording hashes for the paired retest. Skip to 1:49 in the separate long recording to hear the caller return. |
| [Model trials](results/model-race.csv) and [paired chat replay](results/model-paired.csv) | Time to first text, quality checks, character counts and the returned service tier |
| [LiveKit call](results/audio/dialogue/livekit.json) and [Pipecat call](results/audio/dialogue/pipecat.json) | Caller instructions, stereo timing, audio hashes, token usage, transcripts and SIP packet counts |
| [Turns](results/turns.csv) and [generations](results/generations.csv) | Split turns, withdrawn drafts and each model request. Request-relative times are in milliseconds. |
| [Groups](results/groups.csv), [categories](results/categories.csv) and [pairs](results/comparisons.json) | Counts, percentiles and paired differences by block. Interruptions have their own recovery metrics. |
| [Waveform review](results/Review.html) and [detector sensitivity](results/detector.csv) | The range of timings when thresholds vary. Q027 spans 500 ms. The `stable_passed` count in groups.csv omits it. |
| [Budget ledger totals](results/reservations.json) | Conservative local reservations across every phase, including pilots and demo narration |
| [Manifests](results/manifests/), [decision](results/freeze.json) and [events](results/events.jsonl.gz) | Settings, version hashes, one record per worker event and anonymous session IDs |
| [Baseline revisions](results/revisions/) | Source snapshots matching the original worker hashes and earlier browser recording logic. Remove the final `.txt` when comparing files. |

Trace a row by `phase` and `trial_id`. For example, `runs/screen/T071/call.wav` contains the measurement audio, `record.json` contains the caller clock and `events.jsonl` contains the worker timeline. Use the WAV for timing. The standalone page embeds lossless audio for the four conversations and compressed previews for the scored trials. Rebuilding summaries checks hashes and rescans audio. No API is called during export.
