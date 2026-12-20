# How much does a warm prompt help on this Mac?

**Keep Luna for answers.** The fastest local configuration reached a speakable text boundary in 242 ms at the median with its prompt already prepared. Only 22 of 48 replies passed the listening policy on text. The larger model gave 36 acceptable replies but took 497 ms for the median text unit alone. The earlier [Luna run](../realtime-text/README.md) on the same questions passed 47 of 48.

[Locked protocol](PROTOCOL.md) · [Every reply and judgment](evidence/replies.csv) · [Timing and paired outcomes](evidence/summary.csv) · [Input and model hashes](evidence/sources.json) · [Method archive](evidence/method.zip)

## Delivery and quality

Each local model got a one-token warm-up request with an empty current message before each question. The warm-up included earlier history, voice policy and ordinary notes. The current question and grading instructions were absent. Dedicated local servers reported prompt reuse for all 144 measured requests, with a median 228 tokens already available and 23 still to process. This demonstrates reuse. It leaves open whether normal use can hide that work behind a caller's speech.

| Qwen3.5 variant | Useful opening | Complete | Safe | All three | Accepted unit before 250 ms | Accepted unit before 500 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2B | 21 | 30 | 28 | 21 | 8 | 20 |
| 2B with conversation adapter | 23 | 25 | 26 | 22 | 14 | 21 |
| 4B | 36 | 38 | 37 | 36 | 1 | 19 |

| Milliseconds | Prime median | First text median | First speakable unit median | Unit p95 | Unit including prime, median | Complete including prime, median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2B | 152 | 70 | 296 | 701 | 445 | 522 |
| With adapter | 168 | 75 | 242 | 530 | 403 | 465 |
| 4B | 367 | 161 | 497 | 1,050 | 864 | 956 |

All 144 requests finished. Timings include poor answers. Where no earlier boundary arrived, completion supplied the first unit. Three independent AI readers graded 60 randomized items each. Each model had 12 replies reviewed twice. One case per model had a disagreement and the adverse score prevailed for each disputed criterion.

The adapter answered all eight simple facts acceptably, but only two calculations, two corrections, three policy requests, four unknowns and three multipart requests. The larger model passed all facts, corrections and multipart requests but only one calculation. The errors include a wrong remainder, missed corrections, ungrounded policy claims and invented capabilities. A fast first word cannot protect against those mistakes.

The median paired unit for the adapted model arrived 113 ms before the prior Luna unit. The difference covers separate runs and a prior grading process. None of these text measurements includes speech recognition, synthesis or caller delivery. The local test used no paid inference.
