# How far should the private recognizer listen?

**Keep the 176 ms reset as the comparison setting.** A 560 ms wait recovered eight complete readings on 24 intact requests with pauses. It also mixed two separate requests in all 12 tests with a 320 ms gap. Neither setting separated the short 96 ms pairs. These are private transcripts. Neither setting could authorize playback in this test.

[Fixed comparison](PROTOCOL.md) · [Every case](cases.csv) · [Matched cases](paired.csv) · [All outcomes](summary.csv) · [Timing health](blocks.csv) · [Input and method digests](plan.json) · [Exact replay code](methods.zip)

### One request with a pause

Six questions were recorded twice and played in both orders. The earlier reader got zero complete word sequences across those 24 occurrences. The longer reader matched on eight, covering three distinct questions. Seven arrived before nominal speech end. The median first hit was 132 ms early among the eight. All eight still matched on the final reading, but only six in two distinct questions also matched the more restrictive identity used by the planner. The first voice contributed two word matches and the second six.

### Two requests close together

Three pairs of unrelated requests were each played four times per gap and setting. A mixed partial needs two distinct words unique to each side, heard in order. To count both cleanly the recognizer must have supplied the first in time, the second independently and no mixed partial.

| Gap and reset | Reset between requests | Mixed partial | Exact first + second as a single update | Second alone | Both cleanly |
| --- | ---: | ---: | ---: | ---: | ---: |
| 96 ms · 176 | 0 | 12 | 8 | 0 | 0 |
| 96 ms · 560 | 0 | 12 | 8 | 0 | 0 |
| 320 ms · 176 | 12 | 0 | 0 | 10 | 8 |
| 320 ms · 560 | 0 | 12 | 8 | 0 | 0 |
| 704 ms · 176 | 12 | 0 | 0 | 10 | 8 |
| 704 ms · 560 | 12 | 0 | 0 | 10 | 8 |

Every mixed example still mixed both requests in the last reading. At the middle gap, the reader observed 317–323 ms between the two edges in the microphone stream. A scheduling error large enough to cross the two thresholds would be evident. The maximum write slip was 14.86 ms, the maximum read lag 5.62 ms and there were zero freshness drops. The eight blocks had median host loads between 7.27 and 8.71. The longer setting took 550 CPU seconds for the stream compared with 461, about 19% more. Light file operations and downloads proceeded in the background. The same questions and recordings recur, so these counts cannot give population rates.

Testing an adaptive reset requires a causal decision using completed readings already available to the worker. It must also preserve independent requests and work when the decoder is busy. No experimental timing in this table counts as a useful answer under 500 ms.
