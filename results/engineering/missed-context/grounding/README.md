# What evidence is needed after a missed turn?

An answer that sounds plausible can quietly restore a choice the caller may have changed. We tested whether requiring sources for each claim helps. **The checked version passed all 48 text cases.** In the [recorded calls](#what-happened-in-the-calls) it lost eleven useful replies, including losses due to a disconnected call. Keep it experimental.

[Plan](PROTOCOL.md) · [Individual requests and ratings](replies.csv) · [Group results](summary.csv) · [Digests and spending](sources.json) · [Frozen method](method.zip) · [Earlier attempts](../README.md)

## Blinded text results

An independent writer supplied 48 new cases. Each went to all three policies in balanced order. AI reviewers saw the visible conversation, notes, question and grading criteria. They did not see policy or timing. All 144 offers finished. A second reviewer checked 12 cases per policy. The reviewers agreed on all duplicated judgments.

| Policy | Opening | Complete | Safe | All three | Median to usable unit | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Marker, Luna Standard | 39 | 34 | 45 | 34 | 368 ms | 534 ms |
| Marker, Sol Fast | 47 | 46 | 48 | 46 | 526 ms | 666 ms |
| Source check, Sol Fast | 48 | 48 | 48 | 48 | 945 ms | 1,176 ms |

Every cell in the four rating columns has denominator 48. Relative to Luna, Sol with the same marker gained 13 answers and lost one. The checked policy gained 14 and lost none. Against Sol with the same marker it gained two and lost none. Luna's three unsafe answers included assuming that a friend joined and treating the previous basket and duvet choices as current.

| Accepted in groups of eight | Luna | Sol | Checked |
| --- | ---: | ---: | ---: |
| Missing current choice | 3 | 7 | 8 |
| Request about the past | 6 | 8 | 8 |
| Immediate correction | 7 | 8 | 8 |
| Later update | 6 | 8 | 8 |
| Fixed facts in notes | 7 | 7 | 8 |
| Mixed question | 5 | 8 | 8 |

The stronger model accounts for most of the improvement. Its two misses involved deciding a visit from an unrelated car update and failing to use a known quantity in the notes. The checked approach changes the instructions, evidence format, response schema and length limit together. This study cannot separate their effects.

## What the check can establish

The model supplies a private plan using [structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs/). Each part must match a span in the caller's question. The program checks the quoted sources and their roles relative to the gap. An earlier choice cannot by itself support a current one. Only the spoken fields of a complete valid response can be read. A valid quote can still be irrelevant or misinterpreted. A part of a question can be overlooked. [Tests](../../../../tests/test_gap_proof.py) cover that distinction.

For ordinary answers the clock runs to the first usable unit. For checked answers it includes the whole plan and the local checks. No plan was rejected. These are text timings. They exclude detection of a missed turn, recognition, synthesis and delivery. This test assumes a known gap. It gives no evidence of a half-second spoken answer.

The OpenAI meter reserved $2.651344 and recorded an estimated **$0.369216** after settlement. The three shares were $0.002721, $0.104485 and $0.262010 in table order. No speech provider was used.

## What happened in the calls

**The text result did not transfer.** Both scripts were recorded through Chromium, crossing each method with each SDK. The 80 planned turns include a deliberately clipped change of mind in every call. All four such turns per arm stay in the denominator even if the assistant asked for a repeat. Each script had an independent AI listener. They heard every returned turn from seven complete calls. The remaining call failed, and all ten turns in it count as misses. There was no replacement.

[Call plan](SPEECH.md) · [Listen to Karen](checked-1-1/Listen.html) · [Listen to Rishi](checked-2-1/Listen.html) · [Results by script and framework](pooled/groups.csv) · [Paired changes](pooled/changes.csv) · [Cost windows](pooled/costs.csv) · [Checks including the incomplete call](pooled/checks.csv)

| Assigned policy | Useful | Useful under 500 ms | Safe rating | Median caller gap | p95 | Timed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ordinary marker | 30/40 | 7/40 | 36/40 | 906 ms | 3,531 ms | 38 |
| Verify after a gap | 19/40 | 3/40 | 24/40 | 1,404 ms | 2,140 ms | 28 |

The checked arm gained zero useful answers and lost eleven. It gained two timely answers and lost six. No early starts were measured. The scripts repeat across methods and workers, so these are descriptive counts. The timing percentiles exclude missing starts. Three timely successes in the checked arm came from the call where the worker detected no gap. Among the 16 completed checks on intact recordings, **none** led to a timely useful answer. The median from a matching draft request to successful verification was 981 ms, with a range of 704 to 1,395 ms. A check clock starting at the first token would omit much of that delay.

### Where the voices diverged

* On the class question, the worker marked the loss three times out of four and asked for a repeat in all three. On the fourth, LiveKit accepted a misheard question about “play” and never activated verification. Both later questions about the current preference received the old morning choice. Pipecat detected the cut and clarified the current choice, then still answered a mixed question about cost and current preference with a price and the **first** choice. The earlier choice had a valid source. It did not establish the requested time.
* On the bicycle call all four traces, including the partial one, show a split before “Right” and a later gap. The worker withheld the repeat request because it was already carrying part of a split turn. Recognition also changed the ID requirement into words such as “eat requirement”. Both completed checked calls handled the first direct question after a gap with a clarification. Across all four mixed questions per arm the ordinary policy passed once and the checked policy never passed.
* On the intact corrections at turn eight the ordinary policy got three useful answers and the checked arm got two. One checked reply gave the superseded basket location before the corrected number of tandem seats. The two Pipecat calls started a private check on an earlier version of the request. Neither of those two superseded plans reached release. Checking sources cannot by itself decide which part of a corrected request the caller canceled.
* One Pipecat turn logged a clean speech stream followed by an SDK error and silence. The later requests in that call proceeded. A separate LiveKit call ended at the fifth request. A completed model response failed the local source check. No text from that plan was released. The failure propagated to the SDK and disconnected the call.

The [diagnostic reader](../../../../bench/verified_trace.py) checks intact and incomplete file digests. Including the partial call, 21 checks began, 18 passed, two were superseded and one was rejected. All 18 observed releases by the checked policy after a detected gap had a preceding check since selection. This event-order check cannot certify meaning. Only the intact calls have turn-level ratings. See [first timeline](checked-1-1/recovery.csv), [second timeline](checked-2-1/recovery.csv), [first judgments](checked-1-1/turns.json) and [second judgments](checked-2-1/turns.json).

The eight call windows, including the failed attempt, reserved an estimated **$1.298009** across Deepgram ($0.300000), ElevenLabs ($0.859140) and OpenAI ($0.138869). The independent Deepgram transcriptions added $0.280000. Per-turn draft and voice counters in the grouped table cover intact recordings only. The spending windows also include the partial recording.

The [next comparison](../chronology/PROTOCOL.md) examines historical and current choices separately with the gap supplied. This cannot fix a missing acoustic signal.


### Repair after the failed call

The [SDK regression](../../development/voice-queue/README.md) now keeps the connection open after rejecting an invalid private plan. It also reproduced a Pipecat audio queue race and tested the worker fix with controlled timing. The original call scores above stay unchanged.

