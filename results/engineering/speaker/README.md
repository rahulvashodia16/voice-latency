# Independent human questions

**Two of 48** combined attempts gave a useful, complete answer in less than half a second. Both came from LiveKit, at 403 and 425 ms. The text control had zero and the previous policy had three. Keep the current cloud default. The combined strategy reduced spending against the previous policy but lost seven useful replies overall.

[Listen to the 48 matched groups](Listen.html) · [All offers](turns.json) · [Paired results](summary.json) · [Plan](../PROTOCOL.md) · [Eligibility](../ELIGIBILITY.md)

## What callers heard

We sent 24 previously unused questions, each with a different source speaker ID and paragraph, to LiveKit and Pipecat. Each attempt started a fresh call and empty history. Both workers received the same optional paragraph of notes, plus the speech over the browser microphone. Only the controller had the manifest, boundaries and answer key. Each worker had 24 matched groups with the order of the three strategies balanced. The review used the actual stereo recordings. All 144 offers count.

| Strategy | Timed | Median | p95 | Started under 500 ms | Passed listening | Useful after checks | Useful under 500 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Text, early writing and native end | 45 | 1,317 ms | 2,009 ms | 0 | 23 | 20 | 0/48 |
| Combined, also prepare voice and allow an earlier end | 46 | 1,047 ms | 1,622 ms | 4 | 25 | 17 | 2/48 |
| Overlap, previous v23 policy | 47 | 813 ms | 1,554 ms | 7 | 32 | 24 | 3/48 |

The receiver's 48 kHz recording provides a common clock. Median and nearest-rank p95 include nonnegative observed gaps with valid alignment. A hit requires a first new voiced region at least zero and strictly under 500 ms after the full request throughout its annotated end interval. A response must also be correct from its opening, complete, safe and eligible. There were no detected early starts. Using the center mark, original end detector, louder threshold or first judgment alone gave the same timely counts. [Timing marks](../speaker-boundaries.csv) · [By outcome](diagnostics/summary.csv)

| Strategy | LiveKit median / p95 | Useful | In time | Pipecat median / p95 | Useful | In time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Text | 1,298 / 1,956 ms | 10 | 0 | 1,317 / 2,009 ms | 10 | 0 |
| Combined | 999 / 1,345 ms | 9 | 2 | 1,118 / 1,655 ms | 8 | 0 |
| Overlap | 840 / 1,554 ms | 10 | 2 | 812 / 1,164 ms | 14 | 1 |

## Why this did not meet the release rule

Combined won two paired timely comparisons against text, lost none and tied 46. The difference was +4.2 percentage points. Its exploratory 95% interval from 20,000 resamples of the 24 source units was **0 to +10.4 points**. The lower bound had to exceed zero. For useful replies regardless of speed, it gained one and lost four. Against overlap it gained one timely hit but lost two, for −2.1 points (−6.3 to 0). That comparison includes differences in recognition and scheduling. It cannot isolate the effect of any one change.

Three AI listeners divided the 140 recordings. They heard shuffled return audio and saw the question, notes, reference and an independent Nova-3 transcript. They could not see the strategy, worker, generation or timing. A fourth listener independently checked the preselected 30 clips from five source units. There were two safety disagreements and one completeness disagreement, changing overall quality on two clips. The stricter judgment applied. The transcript sometimes obscured a correctly spoken word or missed a repeated sound. There was no human listening panel.

**Missing and silent calls.** One combined setup failed to bind a local port. Three other attempts on one LiveKit question failed at the handoff from generated text to synthesis. After two consecutive failures the controller stopped. It resumed on the first never-attempted offer. Two text calls produced a recording without an answer. In both, sustained microphone activity went beyond the primary decoder's window, the candidate was withheld and no continuation completed the turn. All six remained misses. The [timestamp check](../word-timing/README.md) explains why the last word alone cannot remove this guard.

## What delayed the 15 useful but late combined answers

* At the scheduled speech end, **11/15** had no matching full request from either recognizer, even after applying the permitted phrase joins. Each of the other four had already sent its draft. [Draft audit](drafts/README.md) · [Aggregate stages](drafts/stages.csv)
* By nominal +500 ms, nine had permission but lacked opening audio, five lacked both, and one had audio without permission. For the nine, the median first matching reading came at +294 ms and the paired median delay from that reading to provider submission was 2.3 ms. [Delays](drafts/delays.csv) · [Barriers](drafts/barriers.csv)
* Holding actual permission, synthesis submission and the measured downstream residual fixed, instant processing after both steps could only put **3/15** within reach. Six already had a late synthesis submission alone, one had late permission alone and five were late on both. This is an optimistic diagnostic, with no assumption that voice could actually be delivered instantly. [Calculation](../../../bench/headroom.py) · [Budgets](diagnostics/budget-summary.csv)

Recognition, writing and synthesis can overlap. The median matching request started at +250 ms, with 357 ms to the first token and 238 ms to audible PCM from synthesis submission. Median permission came at +563 ms. One timely reply could use an identical private opening prepared before the matching draft was sent. The stage medians have different origins and should not be added together. [Timing distributions](diagnostics/timing.csv) · [Per offer](diagnostics/outcomes.csv)

## Splits and word accuracy

The primary recognizer ended more than once on 4 text, 13 combined and 14 overlap calls. Three of the four useful losses against text occurred on a change from a single end to a split. All 31 splits still produced a single logged answer. They fail the predeclared single-final rule. Even counting just SDK finals would leave text and combined at zero and two timely replies and increase overlap to five. The quickest combined split took 655 ms. [Endpoint audit](endpoints/README.md)

The combined worker requested 51 manual ends. Flux attributed 45 ends to manual commands, including 11 later superseded. A command can race a natural end. The traces cannot assign every split to a command. The [Flux guide](https://developers.deepgram.com/docs/flux/force-end-turn) discusses both supplied and decoded audio. A [December release note](https://developers.deepgram.com/changelog/2026/12/16) refers to self-hosted software. We did not assume the same behavior on a regional managed endpoint.

Fourteen of 46 measured combined requests matched the normalized reference words, 16/45 for text and 11/47 for overlap. Even exact words did not guarantee a useful answer. Conversely, some answers were accurate despite a different transcript. The measured word edit totals were 75/512, 75/497 and 84/520 respectively. Missing requests remain visible in the separate all-offer word counts.

## Load, reservations and reproducibility

The local preview failed to start on four text and four combined calls. Admission load exceeded three times the Mac's ten logical CPUs for six offers in each arm. Among the 33 combined offers admitted at a one-minute load of ten or less, the median was still 1,066 ms. Host contention contributed to some problems but cannot explain the result on its own. These are observational groups. [Load](diagnostics/load-summary.csv) · [Runtime](diagnostics/runtime.csv)

| Strategy | Answer drafts | Submitted voice units | Estimated spend | Per offer | Per useful timely answer |
| --- | ---: | ---: | ---: | ---: | ---: |
| Text | 294 | 4,009 | $1.707 | $0.036 | Undefined |
| Combined | 306 | 5,683 | $1.989 | $0.041 | $0.995 |
| Overlap | 880 | 17,614 | $6.129 | $0.128 | $2.043 |

These figures use isolated global ledger windows, including charged or reserved work that never played. Rates use unrounded totals. Independent review added $2.80 of Deepgram reservations. Call-specific costs reconciled on 46 combined, 47 text and zero previous-policy attempts. The older policy lacks comparable receipts. No arm has a certified cost per timely answer. These local estimates cannot establish an invoice.

The frozen implementation archive had SHA-256 `28d79d06a516ca379ed7ce8b164103c3accaf247347d55cd1be1f9af5fa2eddf`. The original schedule, attempt log, recordings and archive are in `runs/speaker-held-1` on this Mac. The [selection program](../../../bench/speakers.py) pins [SLUE-SQA-5](https://huggingface.co/datasets/asapp/slue-phase-2/blob/e2989c55a53593a8e39b8f8ebdb47ccaccbe484a/README.md). The [player](Listen.html) includes attribution. Source IDs do not establish biometric independence. This limited sample of contextual English questions cannot establish performance across accents, real rooms or public telephone calls.


## Later microphone check

In this study 140 of 144 offers aligned. Of those, 84 had a 10 ms insertion of quiet between matching microphone samples. Of five previously timely replies, two matched the full source within one PCM count. The [waveform audit](../development/microphone/README.md) did not change these earlier scores. It limits claims about delivery of identical audio and motivates keeping the simulated source connected across prompts.
