# What if the caller is one word away from a complete request?

**Keep the predictor offline.** A correct guess could start text work sooner. Wrong ones can also delay work on words the caller actually said. In one capacity test, eight requests moved at least 75 ms earlier and two moved at least 75 ms later. Only two more started before the end of speech. No predicted text was used on a call.

[Development coverage](sources.csv) · [Timing limits](limits.csv) · [Prediction totals](summary.csv) · [By turn](predicted.csv) · [Capacity tests](pressure.csv) · [Capacity by turn](pressure-turns.csv) · [Inference](../../../../bench/word_lead.py) · [Simulation](../../../../bench/word_pressure.py)

## How much time is available?

The 181 eligible turns come from [200 development offers](../pacing/README.md). Exclusions include missing or ambiguous finals and hearing evidence that prevents an ordinary text match. The turns include repeated scripts. The separate 31 public recordings combine a regional recognizer and a local preview that ran at different times.

Two hundred milliseconds before each nominal speech end, 43 of the 181 already had the exact final text somewhere in the private or primary stream. A further 98 had provided the exact prefix except for one word of an eligible request. Only 14 of these missing last words were present in the notes. This hindsight bound gives no way to distinguish the right guess from a new phrase or a correction. The target here is what was **transcribed**, which can itself be wrong.

A local Qwen 3.5 2B reader saw the call notes and an observed prefix. It had four output tokens, greedy decoding, no examples, target, timing, role in selection or way to authorize speech. A single alphabetical word followed immediately by sentence punctuation could supply a provisional cache key. We measured 1,059 distinct inputs once each and charged the observed time again on every occurrence. The median was 64.4 ms. An inference in progress kept its lane until completion, even after supersession.

## Two estimates with different assumptions

| First distinct readings with one speculative start allowed | Candidates | Earlier exact match | At least 75 ms earlier | Exact before −200 ms | Exact before speech end |
| --- | ---: | ---: | ---: | ---: | ---: |
| 181 conversation turns | 145 | 19 | 18 | 43 → 51 | 132 → 137 |
| 31 public clips | 20 | 5 | 5 | 11 → 15 | 27 → 28 |

This first calculation compares first availability **without** provider competition. A word without terminal punctuation helped only once on each set with that same cap. The unrestricted rows in the tables use a cap of zero for unlimited proposals. There was no actual answer generation.

We then ran the [current private planner](../../../../workers/turn_policy.py) on every recorded update. The second estimate cancels work on a changed reading, including a reversion, or resumption. It clears earlier guesses at a split, keeps spent requests in the turn budget and charges all predicted writers against the same four concurrent places and eight early starts as other drafts. At least two revision places stay protected. The planner sees only recognition evidence. An unseen guess cannot authorize classification or speech. Only an exact match to a later independently selected request, including uncertainty evidence, can save time.

| Simulated writer duration, 181 turns | Extra answer starts | ≥75 ms earlier | ≥75 ms later | Exact writer started before end |
| --- | ---: | ---: | ---: | ---: |
| 350 ms | 51 | 9 | 2 | 99 → 101 |
| 550 ms | 47 | 8 | 2 | 97 → 99 |
| 800 ms | 43 | 7 | 2 | 92 → 95 |
| 1,000 ms | 41 | 9 | 3 | 87 → 90 |

These rows cap speculative writers at one and keep one concurrent place open. At 550 ms there were 1,523 local inferences, 57 extra guesses admitted and 13 rejected. Some admitted guesses replaced requests that would have started anyway. With no concurrency reserve, nine requests started earlier and four later. On the 31 public clips the one-place reserve moved four earlier and two later, leaving 26 starts before speech end in both versions.

The fixed durations, quiet trajectory and lane assumptions follow the [development replay](../../../../bench/draft_pacing.py). The separate zero-duration rows remove modeled queue pressure and use zero acoustic quiet. These timings omit interference between the reader and other work, response quality, availability of the opening audio and delivery. Using the caller's last sound to score or model quiet in a replay is not an input to a live predictor.

```sh
.venv/bin/python -B -m bench.word_lead runs/word-lead-01 results/engineering/development/word-lead --review
.venv/bin/python -B -m bench.word_pressure runs/word-lead-01 results/engineering/development/word-lead
```

For a new local pass use `--generate` instead of `--review` with a fresh private run and separate result directory. The loader checks the output digest and requires the same set of unique input hashes.
