# How many late replies might faster synthesis help?

On 208 completed development offers, there were 162 useful returns, 24 of them in time. Of the 138 late useful replies, 107 had a comparable submission, permission and audible PCM path, with no hold or abandonment and a nonnegative downstream residual. A **25 ms reduction in synthesis wait moved none** of these paths below half a second. A much larger reduction would matter.

[Calculation](../../../../bench/voice_headroom.py) · [Input hashes](sources.json) · [All 208 rows](details.csv) · [Breakdown](summary.csv)

| Hypothetical synthesis delay | Additional timing opportunities among the 107 |
| --- | ---: |
| 25 ms less than observed | 0 |
| At most 200 ms | 0 |
| At most 100 ms | 13 |
| At most 40 ms | 27 |
| At most 15 ms | 34 |
| Instant | 38 |

These are sensitivity calculations. No additional reply qualifies as a success. The older [local-voice-02 traces](../path.csv) measured the local engine between 10.6 and 20.5 ms from submission to a first block with voice. A different voice can alter pronunciation, buffering, generation load, prosody and correctness. A private draft may be discarded before it would have played. This is a reason to run a new comparison.

For each evaluated response let P be permission, S the exact opening’s synthesis submission, V its first usable audio and G the caller gap. Replacing the observed speech wait by a shorter wait D moves G earlier by `max(P, V) − max(P, S + D)`. Retain any delay beyond the last prerequisite and never make an observed time worse. Count only a projected gap from zero to strictly below 500 ms, with no change to timing marks or reviews. The calculation cannot replace a new call. Questions recur within the [joined](../../joined/README.md), [guarded](../../guarded/README.md) and [clarification](../../clarification/README.md) studies. No independent human test was used.
