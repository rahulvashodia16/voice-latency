# A higher native end threshold prevented four silences in the probe and cost eight early opportunities

The primary recognizer produced more usable English transcripts before a long wait at 0.95. Those transcripts also arrived later. Keep 0.70 by default. These are microphone-side results. There was **no answer generation, synthesis or return playback** in this experiment.

[Plan](PROTOCOL.md) · [Reproduction code](../../../bench/end_confidence.py) · [Hashes](sources.json) · [Per-offer observations](detail.csv) · [All conditions](summary.csv)

All 16 streams finished with the expected input bytes. Each of 57 recordings went to four simultaneous regional English Flux streams. This was an earlier development set. The [protocol](PROTOCOL.md) defines a gate as an observed primary endpoint with at least 220 ms quiet and no acoustic veto. In the table, exact and ready requires one exact transcript and one gate after the reference end. The early opportunity also requires this gate strictly before 400 ms. These bounds omit policy, intent and delivery delays. An apparent gate in a pause can be premature.

| Public speech, 31 clips | No gate | Exact | Exact and ready | Early opportunity | Median / p95 for a single nonnegative gate |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0.70 | 6 | 28 | 22 | 19 | 300 / 574 ms |
| 0.95 | 2 | 29 | 27 | 11 | 429 / 800 ms |
| 0.70 with last-word check | 7 | 27 | 21 | 18 | 334 / 463 ms |
| 0.95 with last-word check | 2 | 29 | 27 | 11 | 411 / 734 ms |

With the standard manual policy, all six missing gates at 0.70 were native endpoints with the right words. At 0.95 four recovered, from 429 to 800 ms. Three recovered through manual endpoints. Two stayed withheld. None of the 11 early opportunities at 0.95 was new. Early primary decisions with unaccounted sound were also observed on real calls. One cannot know those words were correct without the test reference. A [quiet continuation](../continuation-check/README.md) can be missed by multiple decoders.

On the ten Rishi turns, both thresholds had four splits, six exact readings and three premature gates. Early opportunities went from two to three. On the ten Daniel turns, both had five splits, eight exact readings and three premature gates. Early opportunities fell from four to two. On the six shorter ambiguity questions, both had three exact readings and zero splits or early gates. Early opportunities went from two to one. The guards used in the [full conversation](../guarded/README.md) can wait through an opening or a correction where this minimal probe would have opened a gate.

The maximum send slip was 26.62 ms, and no service timeout determined a final. The four conversations together reserved $0.72 for recognition. A higher threshold increases reliance on [manual decisions](https://developers.deepgram.com/docs/flux/force-end-turn). In the public sample they increased from six to 25 out of 31. The test gives no evidence that either policy by itself meets the caller target.
