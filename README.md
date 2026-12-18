# Half Second

A reproducible voice-agent comparison. One caller reaches either LiveKit Agents or Pipecat through the same local LiveKit room server. Both agents answer questions about a fictional appointment desk. A separate OpenAI Realtime experiment tests the provider's own eagerness control.

[Watch the 49-second AI calls](results/AI-Calls.mp4) · [Download captions](results/AI-Calls.srt) · [Watch the original study](results/Demo.mp4) · [Open the slides](results/Findings.pdf) · [Read the findings](REPORT.md) · [Listen to the trials](results/Listen.html)

**Hear the conversation.** A voice model called each agent over local SIP. It asked for an appointment and heard the actual telephone audio before deciding what to ask next. [LiveKit](results/audio/dialogue/livekit.wav) and [Pipecat](results/audio/dialogue/pipecat.wav) each handled three questions in a continuous call. These synthetic conversations are separate from the scored trials.

## What worked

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

## Review it in a minute

Download **[Listen.html](results/Listen.html)** and open the file locally. Everything needed to play the examples is embedded. No sign-in, phone number, microphone or API key is needed. The recording has the synthetic caller on the left and the agent on the right. Listen with both channels enabled.

1. Start with **Held-out test**. The bars show wait times for valid answers. The pass counter includes every attempt.
2. In **Turn detection**, select **T038** and **T037** for the same correction, then **T020** to hear a premature reply. **T071** demonstrates a simple closing-time question.
3. In **Longer questions**, play **X024** for a LiveKit reply in 389 ms and **X040** for a Pipecat reply in 422 ms. In **New questions**, compare **V024** (60 ms) with **V007** (137 ms early) and **V008** (two replies).
4. Try **Realtime eagerness** for the low, medium and high settings. In **Telephony lab**, compare **G003** (a complete SIP answer) with **G023** (a fragment after a pause).
5. In **Eagerness on SIP**, compare R001, R002 and R003. In **Fast path on SIP**, compare S005 with S006. In **Faster drafts on SIP**, listen to K024 (138 ms) and K021 (1,327 ms early). **General draft** covers all six kinds of question.
6. Choose **AI calls** for the two continuous conversations. Select a turn to jump to its recording.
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

### Try a real agent

Set `DEEPGRAM_API_KEY`, `OPENAI_API_KEY` and `ELEVENLABS_API_KEY` in the shell. If you use a private file, copy [.env.example](.env.example) to `.env`, fill in the three values and load it with `set -a`, `source .env`, then `set +a`. The app never reads a credentials file automatically. OpenAI Realtime alone needs only the OpenAI key.

```sh
make live
```

Open **Test a call** on the local page. Choose a worker, a setting and a recording, then click **Start call**. After a recorded question, the local server measures first audio in memory using the benchmark detector. This is a timing check only. Review the transcript and WAV for correctness.

To speak, select **Use microphone** and wear headphones. Try “What time do you close?” followed by “Sorry, I meant when do you open?” Use **End call** to stop. **Download stereo WAV** saves both sides. Microphone calls have no labeled end of speech, so the app leaves their timing blank.

Calls send speech and text to their respective providers. Use synthetic or consented inputs. The controller binds to loopback, issues two-minute room grants and permits one active session. Keep `.local/`, `.env` and private diagnostics out of shared files. This is a development server. Do not expose it to the internet.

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

**Spend controls.** `control/budget.py` reserves funds in `.local/spending.sqlite` before each paid session, including failed attempts. The original three-stage runner reserves 2¢ for recognition, 2¢ for the language model and 4¢ for synthesis. Realtime reserves 25¢ for OpenAI. Narration reserves 6¢ per new segment. Reservations are never released. New reservations stop before reaching $30 Deepgram, $30 ElevenLabs or $50 OpenAI. The cascade caps each session at 35 seconds, five generation starts and 240 synthesized characters. The Realtime limit is 25 seconds. These are conservative local controls. Invoices, activity from other machines and account-specific rates are outside this ledger. Keep the ledger when rerunning a study with the same budget.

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

The follow-up trials, conversations and interactive app reserve speech in 60-character blocks at 1¢ per block, pooled across metered calls. The ledger checks each outbound text payload before sending, including canceled work and initialization spaces. The single-turn chat comparisons reserve 2¢ per request. A separate 25¢ reservation covers each AI caller. The caller closes its model connection within 25 seconds. The desk can finish speaking over SIP after it closes.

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
| [Model trials](results/model-race.csv) and [paired chat replay](results/model-paired.csv) | Time to first text, quality checks, character counts and the returned service tier |
| [LiveKit call](results/audio/dialogue/livekit.json) and [Pipecat call](results/audio/dialogue/pipecat.json) | Caller instructions, stereo timing, audio hashes, token usage, transcripts and SIP packet counts |
| [Turns](results/turns.csv) and [generations](results/generations.csv) | Split turns, withdrawn drafts and each model request. Request-relative times are in milliseconds. |
| [Groups](results/groups.csv), [categories](results/categories.csv) and [pairs](results/comparisons.json) | Counts, percentiles and paired differences by block. Interruptions have their own recovery metrics. |
| [Waveform review](results/Review.html) and [detector sensitivity](results/detector.csv) | The range of timings when thresholds vary. Q027 spans 500 ms. The `stable_passed` count in groups.csv omits it. |
| [Budget ledger totals](results/reservations.json) | Conservative local reservations across every phase, including pilots and demo narration |
| [Manifests](results/manifests/), [decision](results/freeze.json) and [events](results/events.jsonl.gz) | Settings, version hashes, one record per worker event and anonymous session IDs |
| [Baseline revisions](results/revisions/) | Source snapshots matching the original worker hashes and earlier browser recording logic. Remove the final `.txt` when comparing files. |

Trace a row by `phase` and `trial_id`. For example, `runs/screen/T071/call.wav` contains the measurement audio, `record.json` contains the caller clock and `events.jsonl` contains the worker timeline. Use the WAV for timing. The standalone page embeds full WAVs for the AI conversations and compressed previews for the scored trials. Rebuilding summaries checks hashes and rescans audio. No API is called during export.
