# Reading a short answer directly from call notes

**The local reader was fast enough to be interesting, but it made too many mistakes.** On the second 36-question set, the standard OpenAI answer passed 33 times. Substituting every span returned by the 8-bit reader would have reduced this to 22. The more cautious rules rarely offered anything. No live worker uses these shortcuts.

[Plan](PROTOCOL.md) · [Decision recorded before the second half](DECISION.md) · [Development](development/summary.csv) · [Second half](test/summary.csv) · [Inferences](../../../bench/note_study.py) · [Scoring](../../../bench/note_results.py)

## Results on the second half

Each local rule may return a short fact or abstain. To show how a mixed system would behave, an abstention uses the same OpenAI answer already obtained on that question. This simulation makes no extra API calls. A cloud answer can be wrong too. All 36 offers stay in each denominator.

| Method | Local answers accepted / offered | With fallback | Correct lost / gained vs cloud |
| --- | ---: | ---: | ---: |
| Luna Standard alone | — | 33/36 | — |
| Quantized reader | 15/27 | 22/36 | 12 / 1 |
| Full-precision reader | 14/27 | 21/36 | 13 / 1 |
| Local 2B model quoting the notes | 7/13 | 29/36 | 5 / 1 |
| Restricted span, either reader | 3/3 | 33/36 | 0 / 0 |
| Restricted span and quote agree, either reader | 1/1 | 33/36 | 0 / 0 |
| Grammar match or grammar plus reader | 0/0 | 33/36 | 0 / 0 |

The cloud misses were two unresolved details and a correction. Several local outputs identified real words in the notes but answered a different part, ignored an exception or repeated outdated information. Genuine text from the notes can still be the wrong thing to say. [Per-question substitutions](test/decisions.csv) · [Blinded reviews](test/judgments.csv)

Each half had three independent AI readers for writing. The first half contained 72 distinct outputs and 17 second judgments. The second contained 76 distinct outputs and 19 second judgments. No criterion differed between readers on duplicated items. The written agents received no caller audio or clock. No prediction appeared in the independent audio studies.

## Timing and usage

Across all 36 second-half questions including abstentions, the warmed 8-bit reader took a median 9.6 ms, the full-precision reader 10.4 ms and the local quote model 245.8 ms. The 95th percentiles were 14.0, 14.1 and 553.1 ms. The first two startup times were 346 and 601 ms. Luna's first sentence took a median 381 ms. Local times include the process round trip. The 72 ordinary cloud control requests together posted $0.002983 to the project OpenAI ledger. The two isolated model downloads were verified against their pinned hashes.

The answers and categories were created for this test. The results measure factual fidelity on this mix. Timing omits recognition, deciding the caller has finished, synthesis, playback and caller return. No local rule met the predeclared development conditions. Three favorable substitutions in the second half cannot override that decision.
