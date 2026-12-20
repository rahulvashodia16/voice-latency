# Half a second to answer

[Watch the live call](Live-demo.mp4) · [Captions](Live-demo.srt) · [Present the findings](Half-Second.pptx) · [Play every turn offline](Listen.html)

**Both agents met the visitor desk demonstration criterion.** They each answered 19 of 20 new questions usefully within 500 ms. Every answer started within the time limit. The same opening time question tripped up both agents. The 40 attempts represent 20 distinct questions in two scripted conversations, each played once per framework.

## New conversations

We chose the criterion before testing. Each continuous call needed at least 9 useful answers out of 10 starting in less than 500 ms, with no premature replies. The caller used a different macOS voice and a different paragraph of facts for each venue. The order of the two agents reversed between venues.

| Venue and recording | Median | p95 | Useful under 500 ms |
|---|---:|---:|---:|
| [North Gallery, LiveKit](gallery/run/livekit.flac) | 329 ms | 347 ms | 10/10 |
| [North Gallery, Pipecat](gallery/run/pipecat.flac) | 325 ms | 336 ms | 10/10 |
| [Bay Aquarium, LiveKit](aquarium/run/livekit.flac) | 326 ms | 371 ms | 9/10 |
| [Bay Aquarium, Pipecat](aquarium/run/pipecat.flac) | 329 ms | 394 ms | 9/10 |

Across the four calls, median time to first audio was **328 ms** and p95 was **347 ms**. The slowest start was **394 ms**. All 38 useful replies still qualified with 30 ms of margin. We also redetected both voices directly in the stereo recordings at four thresholds from 0.15% to 1% of full scale. All 40 gaps stayed positive and under 500 ms. This is a small controlled test with synthetic speech. It does not establish a service guarantee for unscripted human calls.

**Listen to aquarium turns two and five.** Both agents answered the question about the first entry with the last admission time, four in the afternoon. The correct opening time was nine in the morning. On turn five the recognizer heard “pen winds” for “penguins”. Both answers still gave the correct feeding time. The usefulness score checks what the caller heard. A second local recognition pass helped review the responses, and the stereo files remain available to check pronunciation.

## Did the agent use the new facts?

For a [separate check](context-check.md), we replaced all ten details in the gallery notes. The new gallery occupied a former train station on Hill Street. Admission changed from free to nine dollars, and audio guides became free. All ten caller waveforms matched their original hashes. Both workers followed the changed facts on all ten questions, and all 20 answers began within 500 ms. The first answer identified the correct building but used the awkward wording “on the former train station.”

Compare the [original](gallery/call.json) and [replacement](changed/call.json) manifests, [input hashes](before-context.txt) and the [LiveKit](changed/run/livekit.flac) and [Pipecat](changed/run/pipecat.flac) recordings. These repeated questions do not enter the fresh score.

## The live recording

[The 43-second video](Live-demo.mp4) shows a separate Pipecat call with the final launcher. The browser changes the setting without dropping the room. At about 5, 13 and 19 seconds, the caller asks the same question under Low, Medium and High. Measured gaps were 813, 384 and 320 ms. Near 31 seconds the caller interrupts an explanation. Playback of the old answer ends 176 ms after the caller starts. A new answer about the entrance begins 336 ms after the question ends. The agent then answers a follow-up. The on-screen estimates use a simpler meter and differ slightly from the recording. The timing comparison below comes from a separate pair of calls.

## How to give the demo

1. Open [the offline player](Listen.html) in Chrome. Select the gallery and play the Friday and Thursday turns. The caller changes the day halfway through the exchange. Compare the same question on both workers.
2. Launch [Start Interview Demo.command](../../Start%20Interview%20Demo.command) on the configured Mac. The launcher runs a local server on port 8793. It selects the conversation adapter and **Adaptive fast**. Put a paragraph of facts in **Call context**. The examples below are optional. Change the facts, choose a worker and click **Start call** with headphones on.
3. Make up a question. Ask a follow-up that depends on the answer. Change **Low**, **Medium** and **High** between turns. Wait for each acknowledgement. Repeat the same words and listen for the change. Choose **Adaptive** to give incomplete statements extra time again.
4. Ask for a long explanation. While it is speaking, interrupt with a new request. Listen for the previous answer to stop, then check whether the new answer addresses the interruption. End the call to download the stereo WAV. Starting a second call clears the history. Stop the local server with Control+C.

The microphone gap on screen is an estimate. The published numbers come from a separate analysis of recorded caller and reply audio. The automatic caller uses the same WebRTC path with a virtual microphone. No public phone carrier, physical speaker or live human microphone took part in this test.

### Optional input

The following facts supply context. You can change them or replace the paragraph entirely.

> The North Gallery is in the old post office on King Street. The doors open at eleven each morning. The gallery closes at seven on Friday and at four on all other days. Entry is free for everyone. Audio guides cost three dollars each. Backpacks must be left in the cloakroom. The sculpture garden is behind the main building. There is no parking on site.

## What changed

Both frameworks use a local LiveKit room on this Mac. Silero detects speech and Parakeet transcribes it. Qwen 3.5 2B with the existing conversation adapter writes the answer. Phonon prepares speech while the agent waits for confirmation. A revised transcript can invalidate that work. LiveKit Agents uses preemptive generation and synthesis. Pipecat begins on an eager transcript and reuses a prepared phrase only if it matches.

The [initial trial](protocol.md) used a fixed 176 ms pause. Each worker answered 8 of 10 Harbor Museum questions and 9 of 10 Railway Museum questions usefully in time. Both workers applied weekend hours on Friday. Both started more than a second early when the caller corrected a day, and both heard “assistance dog” as “assistant’s dog”.

The revised local setup uses the project's [reference instructions](../../workers/guidance.py) to ground replies in the caller's notes. The [adaptive detector](../../workers/recognize.py) waits for 176 ms of quiet after a likely question and 560 ms after a statement. On the same recordings both workers handled the hours and correction, reaching 38 of 40 combined. Both still missed the assistance dog exception. Two changes went in together, so this replay cannot isolate the effect of each. It is separate from the [fresh evaluation](validation.md).

## What switching changed in a call

Both agents heard the same waveform three times. The control changes the application's quiet threshold in the current recognizer. Each change requires an acknowledgement from the worker assigned to that room. These tests cover the local route. The earlier [native OpenAI Realtime test](../../REPORT.md#eagerness-on-telephone-audio) used a different parameter and found no dependable speed ranking.

| Level | Target quiet | LiveKit gap | Pipecat gap |
|---|---:|---:|---:|
| Low | 640 ms | Uncertain | 797 ms |
| Medium | 248 ms | 504 ms | 397 ms |
| High | 176 ms | 445 ms | 361 ms |

A recording discontinuity affected LiveKit’s first turn. There was one observation per setting and worker. These figures illustrate the mechanism. They do not establish a winner.

In the garden calls the agent began an unnecessary refusal to explain gardening. The caller spoke over it and asked about the entrance. The old audio stopped **118 ms** after the interruption began with LiveKit and **124 ms** with Pipecat. Both gave the right street and answered the follow-up about children. The gap from the end of the new question to its answer was 432 ms and 384 ms, respectively. Stopping old speech and starting new speech are two separate measurements.

## Evidence and reproduction

- [Every turn](turns.csv), [summary](summary.json), [review decisions](review.json) and [detector sensitivity](sensitivity.csv). Each folder holds the caller clips, frozen manifest, stereo returns and filtered events. A turn needs a useful answer, no overlap, valid alignment and a first sound strictly below 500 ms. No score comes from a server response timestamp. The p95 of ten aligned responses is the slowest one.
- The evaluation driver owns the recorded questions, expected facts, timing marks and future turns. It fills the regular call form and sends speech into Chromium. Neither worker receives those fields. Both start from a blank conversation. The notes are ordinary background facts. No canned opening or answer lookup is involved. The operator can replace those facts without changing code.
- The [first hashes](before.txt) and [validation hashes](before-validation.txt) identify the inputs and source versions. These are local records, with no external timestamp. The [first version](initial-version.patch) and [validation version](validation-version.patch) patches preserve differences against the current source. After validation, the controller bound pause updates to a single session and the test driver gained a replay receipt. The model and pause policies stayed the same. Replaying earlier clips is a development check.
- With the local prerequisites in the [project README](../../README.md) installed, run the following from the project root. The first command rebuilds scores and the offline player from saved recordings. The remaining commands start fresh calls on the saved questions, keeping the original evidence intact. The replay option checks the inputs and records any code differences in the new run. Use a new output path per run.

```sh
export PATH="$PWD/.local/bin:$PATH"
.venv/bin/python -m bench.interview_review
.venv/bin/python -m bench.interview results/interview/gallery --replay --run runs/gallery-check
.venv/bin/python -m bench.interview results/interview/aquarium --replay --run runs/aquarium-check
```
