# Did the caller ask about the earlier choice or the current one?

**Keep the current source check as an option.** The extra timing instruction cost two accepted replies and introduced an unsupported claim about a current preference. The direct answer with that instruction was substantially faster but did not improve overall acceptance.

[Fixed comparison](PROTOCOL.md) · [144 answers and reasons](evidence/replies.csv) · [Paired scores](evidence/summary.csv) · [Source receipts](evidence/sources.json) · [Methods](evidence/method.zip)

We used the same Sol Fast model on 48 newly written call histories. All contained a marked but unheard caller turn. The existing check requires a finished plan whose cited source and location can be verified against the messages. The two alternatives include a reminder to distinguish timeframes for every requested part. One still checks the sources. The other asks directly for the spoken answer.

| Method | Opening | Complete | Safe | All three | Median to first usable unit | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Existing source check | 48 | 47 | 48 | 47 | 1,068 ms | 1,368 ms |
| Source check with reminder | 47 | 45 | 47 | 45 | 1,195 ms | 1,498 ms |
| Direct with reminder | 47 | 48 | 48 | 47 | 571 ms | 738 ms |

Each column of counts is out of 48. All 144 requests completed. Three blinded AI readers reviewed the texts, with 12 duplicated cases per method and no disagreements. The meter posted $0.753250 for the batch, including no remaining reservation. These times end at the text stage. The checked methods require the complete evidence plan. A direct answer may reach a sentence boundary earlier. Neither measure includes caller speech, voice production or delivery.

| Accepted in groups of eight | Existing | Checked with reminder | Direct with reminder |
| --- | ---: | ---: | ---: |
| Latest choice | 8 | 6 | 7 |
| Earlier choice | 8 | 8 | 8 |
| Choice changed | 8 | 8 | 8 |
| Mixed question | 8 | 8 | 8 |
| Both timeframes | 8 | 8 | 8 |
| Independent | 7 | 7 | 8 |

The checked reminder restored an earlier backdrop as the latest choice after a gap. Its other loss was a question about delivery that failed to resolve the caller's packaging choice. Both checked versions described the outdoor box as available all night, missing the specified 24-hour availability. The direct version answered that question fully but led with the earlier binding before asking about the current one. That was an opening failure.

These results assume a correctly located gap and intact surrounding messages. The [recorded source checks](../grounding/README.md) illustrate what happens when those assumptions fail. The extra instruction did not meet the predeclared criterion for further speech tests.
