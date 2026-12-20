# Does the Realtime text connection help?

**Keep Luna Standard.** It returned a complete opening earlier at the median, passed 47 of 48 cases and had the best p95. Neither Realtime variant qualified for a voice test. The comparison covers three whole configurations. It cannot separate the effects of socket protocol, model and reasoning.

[Fixed plan](PROTOCOL.md) · [Every reply and judgment](evidence/replies.csv) · [Paired scores](evidence/summary.csv) · [Source digests and cost](evidence/sources.json) · [Reproduction archive](evidence/method.zip)

One request went to each of three previously opened connections for each of the same 48 synthetic scenarios. All 144 measured requests completed. The turn, notes, voice policy and available history were equivalent. Text-only Realtime requests supplied their own context outside the server conversation. There was no microphone input or synthesis.

| Path | Useful opening | Complete | Safe | All three | First text median | Usable unit median | Unit p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Responses · Luna Standard | 47 | 48 | 48 | 47 | 312 ms | 373 ms | 596 ms |
| Realtime 2.1 mini | 33 | 40 | 38 | 28 | 502 ms | 561 ms | 697 ms |
| Realtime 2.1 | 47 | 47 | 48 | 46 | 574 ms | 685 ms | 870 ms |

Counts are out of 48. Median paired changes against Luna were 203 ms slower for mini and 319 ms slower for the larger model. Mini was at least 75 ms faster on two cases and at least 75 ms slower on 42. The larger model was that much faster on one and slower on 44. Only Luna produced any accepted first units before 250 ms, two in all. Reaching a text boundary still leaves time for synthesis and delivery.

| Accepted in groups of eight | Luna | Realtime mini | Realtime |
| --- | ---: | ---: | ---: |
| Calculation | 8 | 5 | 8 |
| Fact | 8 | 6 | 8 |
| Correction | 7 | 4 | 7 |
| Policy | 8 | 2 | 7 |
| Unknown | 8 | 3 | 8 |
| Multiple parts | 8 | 8 | 8 |

Mini lost 19 accepted replies and introduced ten new safety failures. For example it contradicted its own arithmetic, reopened a decision after a correction, and confused which day had the earlier deadline. The full model lost one accepted reply by omitting the length of a renewal. Both it and Luna failed on an opening consisting only of a denial before explaining the corrected attendance.

The three blinded AI readers each scored 60 outputs. Twelve cases per arm received two reviews. There were no disagreements on the pass fields. This is a development panel previously used with another instruction. Network conditions and host load vary. The comparison, including three warmups, posted an estimated $0.107145. The separate compatibility test posted $0.001541. Neither retained an outstanding reservation.
