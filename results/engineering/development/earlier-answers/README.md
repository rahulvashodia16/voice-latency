# Would one early generated answer be worth preparing?

**Keep the current gate.** On 420 recorded and scheduled offers, a single early voice request could plausibly move one development reply inside the deadline. It could also displace matching phrases on three existing successes. Neither of the two human samples showed a new opportunity for the combined policy.

[Fixed rule and dependency hashes](FROZEN.sha256) · [Development counts](dev5-summary.csv) · [Development offers](dev5-offers.csv) · [Other counts](rest-summary.csv) · [Other offers](rest-offers.csv) · [Optimistic limit](ceiling.csv)

The worker sometimes finishes drafting a full sentence while the question is growing. The replay considered one earlier complete answer before a longer prompt, allowing a completion of the last word or at most three more words. It excluded uncertain speech, rulings, unrelated questions, resets, and untraceable generation. The single available synthesis slot could be used once. A second rule required repetition. The eventual independent writer would still have to produce the entire exact sentence, with permission and sufficient time to return speech. The model was never given a suggested answer. Giving it one could introduce anchoring errors.

| Group | Offers | Traceable | Proposed | Enough time for text and permission | Identical answer among proposals | Possible new start |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Development combined and private | 40 | 34 | 11 | 3 | 0 | 0 |
| Joined comparison, control | 40 | 29 | 10 | 1 | 2 | 0 |
| Joined comparison, candidate | 40 | 31 | 7 | 2 | 2 | 1 |
| Human primary, combined | 48 | 33 | 2 | 2 | 0 | 0 |
| Second human source, combined | 48 | 28 | 1 | 0 | 0 | 0 |

The possible improvement was Pipecat turn 5 in the [second conversation](../../joined/joined-2-1/Listen.html). Its matching writer finished at +386 ms, permission came at +405 ms and the original voice became ready at +592 ms. The projected deadline on the worker was +462 ms after allowing for the measured handoff and return. A prior submission for identical words could have been ready. The corresponding LiveKit permission came at +574 ms. These clocks use the nominal caller end and fixed downstream observations. A new private submission allows 10 ms for dispatch and assumes 250 ms to audio. No synthetic improvement counts as a caller success.

The estimates keep 48 previous-policy offers visibly outside comparable analysis. The new voice reservations in the two human combined groups would be $0.14202 and $0.08280 before accounting for displaced work, including proposals never used. No money was spent on this replay. The decision function, plan, scripts and source hashes are local under `.local/work/hr-menu-opportunity`. They were frozen before applying the development rule to the other folders. Earlier aggregate results and some example traces were already known.
