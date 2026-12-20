# Can the private recognizer tell when to keep the first clause?

**The extra context helped on the original six paused requests.** The reader recovered the same eight whole requests as the [long fixed window](../boundary/README.md), while keeping separate requests apart in all 12 middle-gap tests. At 96 ms it still mixed every pair. The requests on opposite sides of this comparison were different. A new test needs to use the *same first statement* followed by either a related or independent question.

[Protocol](PROTOCOL.md) · [Paired differences](paired.csv) · [All outcomes](summary.csv) · [Individual readings](cases.csv) · [Decisions](decisions.csv) · [Timing](blocks.csv) · [Plan](plan.json) · [Archived method](methods.zip)

## What changed

At the usual private reset after 176 ms of quiet the test allowed a single extension up to 560 ms. This required a completed, recent reading and a syntactic check for a statement or fragment. A missing, superseded or pending result left the reset alone. The decoder received a continuous microphone stream without turn labels. We tested the predeclared rule on a second pass through the same development material. There was no primary provider, answer model, synthesis or playback.

| Two voices in two playback orders | Ordinary reset | Selective reset |
| --- | ---: | ---: |
| Paused request, exact words by +120 ms | 0/24 | 8/24 |
| Paused request, exact words before the end | 0/24 | 7/24 |
| Paused request, stricter planner identity | 0/24 | 6/24 |
| Two requests 96 ms apart, mixed update | 12/12 | 12/12 |
| Two requests 320 ms apart, mixed update | 0/12 | 0/12 |
| Two requests 704 ms apart, mixed update | 0/12 | 0/12 |
| Both requests clean at 320 ms | 8/12 | 8/12 |
| Both requests clean at 704 ms | 8/12 | 8/12 |

All eight new matches survived to the last reading. They cover three distinct wordings. The first voice contributed one gain per order and the second contributed three per order. Counting repeats as independent evidence would overstate the result. Neither arm produced any clean pairs at 96 ms. Neither lost an independent final reading relative to the other.

## Cost and remaining risk

Across 118 opportunities the test extended 15 times, all on intact requests. Speech resumed 12 times and three extensions expired. At decision time 43 readings were pending, 42 lacked an eligible clause, six lacked a qualifying syntax result and 12 had already used the extension. The oldest accepted snapshot was 172 ms old on the sender clock. Stream CPU rose from 460.85 to 504.26 seconds across four blocks per setting. Peak send slip was 12.45 ms. There were no stale drops.

The extension meets the protocol's threshold for **a second development study**. The first clause alone cannot tell us that a caller intends to continue the same thought. A boundary error can waste an answer slot even with the caller's real transcript still in control. The installed preview keeps its usual short reset.
