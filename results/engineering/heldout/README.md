# Second set of human questions

**Two of 48** combined attempts delivered a useful, complete reply under 500 ms. Both were Pipecat replies, at 426 and 454.7 ms. The text control had none. The combined arm produced more useful replies overall in this sample. It had fewer in the [primary study](../speaker/README.md). The two sets remain separate. Neither clears the [release checks](../PROTOCOL.md#review-and-decision).

[Listen to all 48 pairs](Listen.html) · [Scored offers](turns.json) · [Summary](summary.json) · [Outcomes](diagnostics/outcomes.csv) · [Boundaries](../heldout-boundaries.csv) · [Eligibility](../ELIGIBILITY.md)

## What callers heard

Each worker received 24 previously unused human questions from [HeySQuAD](https://huggingface.co/datasets/yijingwu/HeySQuAD_human/blob/main/README.md), once per strategy. The [selection program](../../../bench/heldout.py) bound 24 distinct paragraphs and audio files. The worker received a clean conversation, the microphone and the unabridged paragraph in the ordinary notes field. The driver held the requested wording, target and timing marks separately. Each question used a new call. No speaker IDs were available.

| Arm | Timed | Median | p95 | Passed listening | Useful after checks | Useful under 500 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Text | 37 | 1,642 ms | 4,305 ms | 32 | 26 | 0/48 |
| Combined | 40 | 1,553 ms | 4,437 ms | 39 | 37 | 2/48 |

| Worker and arm | Median | p95 | Useful | Useful under 500 ms |
| --- | ---: | ---: | ---: | ---: |
| LiveKit text | 1,577 ms | 3,027 ms | 11/24 | 0/24 |
| LiveKit combined | 1,523 ms | 4,437 ms | 18/24 | 0/24 |
| Pipecat text | 1,873 ms | 4,305 ms | 15/24 | 0/24 |
| Pipecat combined | 1,553 ms | 4,263 ms | 19/24 | 2/24 |

Median and nearest-rank p95 use nonnegative aligned starts. Every planned attempt counts in the rate. No early starts were detected. A timely reply must start strictly under half a second throughout the pre-annotated interval. The center and the louder return threshold gave the same two and zero. Using the original detector instead would give six and one. A sound after the final word can move a detector boundary later and make a wait look shorter. We retained the marks made before the calls.

Three blinded AI listeners heard the 89 returned recordings, including silence, with a separate Nova-3 transcription, caller question, source paragraph and answer reference. A fourth independently checked all 19 available returns from the five preselected waveform groups. There were no criterion disagreements on these duplicates. This is a listening check by AI, with no human validation. The control had 27 normalized exact requests in 38 measured transcripts. Combined had 28 in 40. Each arm had 30 word edits, out of 381 and 404 measured words respectively. Missing requests remain visible in the [all-offer counts](diagnostics/summary.csv).

For timely answers, combined gained two pairs, lost none and tied 46. The exploratory 95% interval for the difference was 0 to +10.4 percentage points. For useful replies regardless of speed, it gained 16 and lost five, or +22.9 points (+8.3 to +37.5). These are descriptive resamples of 24 waveforms. Repeated speakers may be present. This secondary analysis cannot choose a winner.

## Why the calls missed

* Seven attempts failed. Two LiveKit calls exceeded a microphone queue, three had text-to-speech handoff errors and one failed in recognition. A Pipecat call timed out. The study paused after two consecutive failures. The resumed schedule began at the first unattempted call. No offer was replaced.
* Twelve other recordings were silent. In eight, later microphone activity vetoed a pending endpoint and the worker abandoned it without receiving a continuation. Three never selected a request. One selected and confirmed a request but hit a generation failure. Silence cannot count as a correct abstention here.
* Of 35 useful late combined replies, 22 missed the remaining time budget on both permission and submission to synthesis. Six missed on permission alone and five on submission alone. Even an instantaneous reply from synthesis after both prerequisites, retaining the observed downstream timing, could put only two in reach. [Budgets](diagnostics/budget-summary.csv) · [Method](../../../bench/headroom.py)
* In the combined arm the matching request started at a median +284 ms, permission came at +952 ms, the first token took 491 ms and speech preparation took 480 ms. These stages overlap and have different clocks and denominators. [Stage distributions](diagnostics/timing.csv)

## Load and cost

The one-minute load exceeded three times the Mac's ten logical CPUs at admission on 25 combined and 27 control attempts. Neither arm had a timely success in that group. In the group between one and three times the CPU count, combined had a 1,139 ms median and text had 1,427 ms. These are observations within the same experiment. Conditions changed as the study progressed. They cannot isolate an effect of load. Local recognition previews failed to start on five combined and four text attempts. [Load categories](diagnostics/load-summary.csv) · [Runtime](diagnostics/runtime.csv)

The control started 249 answer drafts, submitted 3,801 voice units and reserved an estimated $1.741 for calls. Combined also started 249, submitted 5,163 units and reserved $2.008. That is $0.036 and $0.042 per offer respectively. The separate Deepgram review reserved $1.78. Global windows cover all attempts. Individual cost records reconcile for 43 control and 45 combined attempts. Full cost per timely answer remains uncertified. [Local ledger](../COSTS.md)

The frozen source archive for both independent studies has SHA-256 `28d79d06a516ca379ed7ce8b164103c3accaf247347d55cd1be1f9af5fa2eddf`. This Mac retains the schedule, failures, recordings, traces, audit and source in `runs/heldout-held-1`. Later engineering fixes leave those scores unchanged.

## Later microphone check

In this study 89 of 96 offers aligned. Of those, 36 had a 10 ms insertion of quiet between matching microphone samples. One of two previously timely replies matched the full source within one PCM count. The [waveform audit](../development/microphone/README.md) did not change these earlier scores. It limits claims about delivery of identical audio and motivates keeping the simulated source connected across prompts.
