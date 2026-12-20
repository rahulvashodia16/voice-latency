# Which recognizer has the whole request while the caller is still speaking?

**Keep Parakeet v2 with a blank retry for the private preview.** A continuous decoder made many small updates. The last word still arrived too late on most calls. A longer window on Parakeet recovered some complete questions, especially across pauses. Keeping words through every pause can also join [two separate requests](../transfer/README.md). The default reset stays at 176 ms.

[Plan and models](PROTOCOL.md) · [All groups and orders](tables/summary.csv) · [Matched gains and losses](tables/paired.csv) · [CPU, startup and timing](tables/blocks.csv) · [Checksums](tables/provenance.json) · [Original sources](source.zip) · [Scoring support](support.zip)

## Why a fast decoder can be late

Across the two presentations of each of 31 public recordings on linear audio, the short reset Parakeet v2 used about 201 seconds of CPU over 315 seconds of playback. Nemotron used 74 and Zipformer 14. Nemotron emitted 406 updates, eventually matching 40 questions exactly, yet produced just **two stable matches before speech ended**. Among those 40 final matches, the median stable reading arrived about 188 ms after the last sound. For the 54 final Parakeet matches the median was about 179 ms before the end. The groups underlying these two medians differ. A decoder's per-chunk speed and its time to produce the last word answer different questions. Thread counts and model sizes also differ.

The same test on an earlier primary transcript asks a narrower question. For how many recordings did any local reading before the last sound contain the precise text that the regional Flux recognizer had produced separately? Out of 62, the short reset reached 44, the longer reset 46, Nemotron two and Zipformer zero. This can include wrong and subsequently revised readings. The real planner can still choose different wording if there is evidence of a second hearing.

## Stable before the end

An exact hit in this table allows the [evaluation spelling convention](../../../../bench/decoder_screen.py) for digits. Require all later text in the last segment to keep matching. Include the final second of updates even when they reverse an earlier correct guess. A split with a blank final segment cannot inherit a match. This is an offline microphone replay. PCMU denotes a local 8 kHz codec round trip. The decoders received the same unmarked 20 ms packets. No recognition service, answer model or speech synthesis participated.

The last two columns compare the long and short Parakeet resets. The final column counts recordings for which the change repeated in both presentation orders. Each recording contributes twice in all earlier columns. The two synthetic dialogue sets repeat the same ten prompts.

| Material | Signal | Attempts per arm | 176 ms | 560 ms | Nemotron | Zipformer | Long gains / losses | Both orders |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Public | PCM | 62 | 45 | 48 | 2 | 0 | 3 / 0 | 1 / 0 |
| Public | PCMU | 62 | 45 | 45 | 3 | 0 | 2 / 2 | 1 / 0 |
| Dialogue 1 | PCM | 20 | 4 | 6 | 0 | 0 | 2 / 0 | 1 / 0 |
| Dialogue 1 | PCMU | 20 | 2 | 4 | 0 | 0 | 2 / 0 | 1 / 0 |
| Dialogue 2 | PCM | 20 | 8 | 12 | 0 | 0 | 4 / 0 | 2 / 0 |
| Dialogue 2 | PCMU | 20 | 7 | 12 | 2 | 0 | 5 / 0 | 2 / 0 |
| Names | PCM | 24 | 4 | 8 | 0 | 0 | 4 / 0 | 2 / 0 |
| Names | PCMU | 24 | 4 | 6 | 0 | 0 | 2 / 0 | 1 / 0 |
| Quantities | PCM | 96 | 44 | 65 | 2 | 0 | 21 / 0 | 10 / 0 |
| Quantities | PCMU | 96 | 40 | 54 | 0 | 0 | 15 / 1 | 7 / 0 |

Over 444 presentations per decoder, the four totals in table order were **203, 260, 9 and 0**. At strictly less than 120 ms after the last sound they were 243, 326, 42 and 0. Final matches were 251, 339, 189 and 114. The longer Parakeet reset reduced apparent splits from 150 to 24. These isolated questions have no competing next request. No decoder was disabled, and none of the recorded updates was dropped. The largest measured scheduling slip was 30.99 ms, during the forward PCMU quantity test with the longer reset.

## When the recognizers agree but the prompts differ

For each of 48 quantity recordings and two signal formats, pair both local presentations with the earlier regional Flux final from an independent play of the same signal. The [comparison](../../../../bench/quantity_preview.py) reconstructed the original [192 rows](../../quantities/trials.csv) across both regions byte for byte before selecting the regional subset. The earlier driver has since gained a regional mode for a different corpus. The socket implementation is unchanged. Both hashes are [recorded](quantities/sources.json).

| Signal and reset | Presentations | Correct primary words | Stable early reference | Stable early worker identity |
| --- | ---: | ---: | ---: | ---: |
| PCM, short | 96 | 84 | 44 | 8 |
| PCM, long | 96 | 84 | 65 | 8 |
| PCMU, short | 96 | 82 | 40 | 8 |
| PCMU, long | 96 | 82 | 54 | 9 |

Here the last column requires stable exact agreement with the earlier primary request under the worker's own identity comparison. The extra accuracy with a long reset rarely made the prompt reusable. Wording, including how numbers are written, matters. [By family](quantities/summary.csv) · [Matched differences](quantities/paired.csv) · [Individual comparisons](quantities/detail.csv) · [Method](quantities/method.zip)

## Can the writer anticipate a different spelling?

The [offline shadow planner](worded/method.zip) keeps the real hearing and the original admission limits. It can redirect a local draft toward the ordinary English spelling of an eligible integer and reuse it only if the independent primary later produces that exact wording with the same hearing evidence. A wrong number, a later correction or a different final form can make the draft worthless.

Combine the independently recorded local and primary event arrivals after accounting for their different leading silences. Keep the microphone quiet counter at zero to isolate drafting during speech. Hold a simulated request slot for 550 ms after each launch in the main comparison. Four slots serve private work, including intent checks. That occupancy is an assumption. It is neither an observed wait nor a prediction of response time. Actual availability of a selected draft also depends on connection admission, text and speech delivery, timing of endpoint requests and cancellation.

| Signal and reset | Before caller end, original | With private spelling | Gains on correct primary words / total gains | Earlier / later by at least 75 ms | Writer launches before / after |
| --- | ---: | ---: | ---: | ---: | ---: |
| PCM, short | 26/96 | 38/96 | 10 / 12 | 21 / 0 | 376 / 348 |
| PCM, long | 24/96 | 40/96 | 14 / 16 | 25 / 0 | 409 / 376 |
| PCMU, short | 42/96 | 50/96 | 8 / 8 | 18 / 0 | 391 / 363 |
| PCMU, long | 40/96 | 48/96 | 8 / 8 | 17 / 0 | 396 / 369 |

No originally early start became late at that setting. The short PCM comparison gained 21 early starts when private arrivals were moved 160 ms earlier and eight when moved 160 ms later. A slot held for a full second left seven extra early starts on short PCM. Across seven separate scenarios for 181 earlier turns the same change left aggregate timing and writer counts unchanged. Repeated plays are dependent. Faster drafts on two incorrect primary readings in the main PCM comparison illustrate why speed alone cannot select the new rule.

[Per-presentation calculations](worded/observations.csv) · [Timings and assumptions](worded/summary.csv) · [Historical comparison](worded/historical.csv) · [Hashes](worded/checks.json) · [Separate live test design](../../development/spoken-integers/PROTOCOL.md)

## Verification

All 1,776 planned attempts were present. Two complete runs of the [audit](../../../../bench/stream_audit.py) agreed. A third pass from the archived implementation reproduced the tables. The quantity and writer comparisons were each regenerated in a separate directory and compared byte for byte. To verify the original stream data on this Mac after changing the workers, use the following commands from the project root. The [private reconstruction](recheck.py) needs the original local recordings, models and environments. The [summary calculation](totals.py) needs only the exported tables.

~~~sh
d=results/engineering/preview/streaming
.venv/bin/python -BI "$d/recheck.py"
.venv/bin/python -BI "$d/totals.py"
~~~

