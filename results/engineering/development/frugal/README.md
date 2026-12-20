# Does doing less private work also protect the final answer?

**Leave the worker unchanged.** The revised planner used fewer requests in two more dialogues. Under a slow response scenario it delayed one matching draft by **591 ms** and another by **179 ms**. The loss can exceed the entire caller timing budget. No call used this planner.

[Fixed plan](PROTOCOL.md) · [Replay code](../../../../bench/frugal_transfer.py) · [Methods at collection](transfer/method.zip) · [Checksums](transfer/inputs.json) · [All transfer comparisons](transfer/paired.csv) · [All settings](transfer/summary.csv)

## Motivation and first replay

A private transcript can end in a question mark while the last word still signals an unfinished request. The first revision deferred a weak, unconfirmed local reading of this kind. It also deferred a low-confidence primary prefix already extended by the local decoder. This saved work, but spending fewer draft slots delayed the ordinary switch to closer spacing. Two matching requests started later in the main development replay.

We separated this spacing decision from the provider quota. An otherwise eligible, distinct deferred fragment can count toward the switch to closer spacing. Only real starts spend the quota. The change can never directly release spoken material. On the same 181 requests at 350 ms simulated occupancy and eight drafts, projected starts fell from 852 to 797 for answers and from 159 to 118 for intent classification. Five matches advanced and none slipped. Three more crossed speech end. At 800 and 1,000 ms occupancy, **three slipped in each setting**. See [the first attempt](initial.csv), [the revised attempt](development.csv), [the seven scenarios](scenarios.csv) and [pressure traces](pressure.csv).

## Check on two other conversations

We reproduced all 1,267 earlier estimates before comparison. From the two [matched conversation sets](../../concise/AUDIO.md), 147 of 160 turns allowed a unique reconstruction. Six in the first script and seven in the second had a logged alternate hearing and were excluded from this replay. [All offers by arm](transfer/coverage.csv). Those exclusions do not apply to the caller study.

The following rows assume eight drafts, simulated 350 ms occupancy for each answer or intent request and the original estimate of quiet. The earlier script uses Karen and the later one uses Rishi. Every question repeats across the two voices and both workers.

| Script | Estimator | Answer starts | Intent starts | Capacity refusals | Matching launch before end | More than 120 ms early |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Karen · 74 | Current | 405 | 68 | 5 | 25 | 12 |
| Karen | Skip prefix only | 401 | 68 | 5 | 25 | 12 |
| Karen | Revised | 396 | 63 | 5 | 27 | 12 |
| Rishi · 73 | Current | 446 | 76 | 3 | 7 | 2 |
| Rishi | Skip prefix only | 446 | 74 | 3 | 7 | 2 |
| Rishi | Revised | 437 | 60 | 3 | 7 | 2 |

Estimated launches for both kinds of request fell by **39 of 995 (3.9%)**, below the original 9.5%. Only three matching requests advanced. Two were the same question on Pipecat with different policies, gaining 214 ms and 159 ms. The third gained 311 ms but was still 153 ms after speech. None slipped in this scenario. Without supplying any estimated quiet the same three advanced, with a much smaller 33 ms gain on the third. Two still crossed speech end.

## Limits of the replay

The real recordings had **873** answer starts on the 147 eligible turns. The control predicted **851**, reproducing the exact count on 116 turns. Matching request timing agreed within 10 ms on 129 and within 75 ms on 134. Simulating occupancy does not reproduce actual queue state. We did not measure the effect of canceling these requests on other users of the connection.

At 1,000 ms occupancy two runs of the **same second question** on LiveKit moved from a primary update to final selection. The prefix-only policy also showed both losses. The delay occurred despite lower total work. Neither this rule nor its combination with the fragment check clears the pressure criterion. These results warrant no dollar savings or new successful answers on the [caller clock](../../PROTOCOL.md).
