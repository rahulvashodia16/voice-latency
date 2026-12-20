# Should a draft trigger a manual end?

**Starting a draft is a poor signal of whether the caller is finished.** The development traces show 236 requests for a manual end. In 74, the worker also recorded the exact acoustic wait it had required. Among those 74, 55 manual endings reached the worker and 19 were followed by a natural end. Of the 55, 17 were followed by more speech and 38 by confirmation.

| Condition tested at the request | Requests deferred out of 74 | Manual continuations touched out of 17 | Manual confirmations touched out of 38 |
| --- | ---: | ---: | ---: |
| No matching draft started | 7 | 0 | 5 |
| No matching first token | 66 | 17 | 31 |
| Short decoded tail and uncertain last word | 13 | 7 | 5 |

[Per decision](requests.csv) · [All 236 and subsets](summary.csv) · [Development input hashes](sources.json) · [Replay](../../../../bench/draft_force.py)

The first two conditions match the displayed request using the worker's ordinary formatting rules. The log cannot resolve every alternate-hearing hint. A first token can be late on a complete question. Using it as permission to request a manual end would delay most confirmed decisions too.

The third condition defers when the decoder has covered less than 160 ms after the most recent detected sound and the last recognized word lacks an aligned confidence of at least 0.99. It can only delay an early command. The proposed values represent two nominal 80 ms recognition updates and a high confidence requirement, chosen on development material. A high score cannot establish that no more words will follow.

The sources repeat several requests. Four of the seven affected continuations came from the same repeated wording. The table counts decisions that would have been deferred **at that instant**. It cannot establish that the next update would prevent a split, change any answer or save any time. The worker logs the command after submitting it, so recognition could already have advanced. A request can race a native end. No policy here authorizes a release or changes the independent scores.

