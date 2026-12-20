# Does a second OpenAI connection help a busy caller?

**Keep one established connection for now.** Sending earlier drafts on the other socket saved a median of 39 ms on the final request in 36 matched comparisons. The interval for the median included zero. The slow end worsened by about 190 ms. Every assigned request completed. We did not change the answer path on this evidence.

[Plan](PROTOCOL.md) · [Every dispatch](requests.csv) · [Clock breakdown](summary.csv) · [Paired comparisons](effects.csv) · [Source and receipts](sources.json) · [Frozen implementation](method.zip)

| Full question on a warm socket | First token after dispatch | First unit from scheduled start | p95 first unit | Completion after dispatch |
| --- | ---: | ---: | ---: | ---: |
| No earlier draft | 296 ms | 352 ms | 657 ms | 410 ms |
| Earlier drafts on the same socket | 325 ms | 407 ms | 602 ms | 451 ms |
| Earlier drafts on the other socket | 290 ms | 356 ms | 792 ms | 413 ms |

All times except p95 are medians. Differences between group medians need not equal the median of within-case differences. The dispatch clock excludes local preparation and writing the request. The scheduled clock includes those costs. Target launches slipped by about 2 ms at the median in every condition.

The same 18 questions ran under one and two earlier drafts. Each comparison kept the final question on the same connection. Earlier traffic started 90 ms before the final question, with a further start 180 ms before it in the two-draft block. All shared targets found the intended earlier work still on their socket. All separated targets found it idle.

| Earlier drafts | Faster on separate | Slower on separate | Median saved | Descriptive 95% interval |
| --- | ---: | ---: | ---: | ---: |
| One | 10 | 8 | 26 ms | −26 to 66 ms |
| Two | 13 | 5 | 40 ms | 8 to 95 ms |
| Both blocks | 23 | 13 | 39 ms | −3 to 69 ms |

The paired resampling unit is a question, retaining both loads in the last row. For two drafts the improvement at the median coexisted with an increase in p95 from 602 to 792 ms. A dedicated connection for each question in this test is more favorable than a worker choosing among growing requests without knowledge of the last one. Do not interpret the comparison as a caller success rate. There was no speech, semantic review or microphone.

The meter settled all 216 requests at **$0.007895** in total. The initial holds summed to $0.069064. The two amounts represent different stages of the same charges and must not be added. No question had two competing writers for its full text in one condition.
