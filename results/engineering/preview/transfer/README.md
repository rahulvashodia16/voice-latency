# When should the preview keep earlier words?

**Leave the selective hold off.** It recovered five continuing requests in time for the private preview check. Each of those five had a matched unrelated question where the hold mixed in old words. Three of those five also lost an otherwise exact early reading. An earlier [test with different first clauses](../selective/README.md) had hidden this trade-off.

[Locked protocol](PROTOCOL.md) · [Matched contrasts](tables/contrasts.csv) · [Outcomes by class](tables/summary.csv) · [All pairs](tables/paired.csv) · [Individual cases](tables/cases.csv) · [Decisions](tables/decisions.csv) · [Timing](tables/blocks.csv) · [Plan](tables/plan.json) · [Method](tables/methods.zip)

## What changed in the audio

Each of 12 first clauses led either to a question that needed those words or to an unrelated request. The two versions had the same first clause and 320 ms of quiet. PCM matched through 288 ms of the gap in every contrast, and for the entire gap in 32 of 48. Both versions used the same synthesizer voice within a pair. Presenting both voices in forward and reverse order gave 96 pairs of decoder runs, 192 sequences. The early deadline below is 120 ms after the second part ends. It measures a private transcript. No language model, voice output or paid API participated.

| Measure | Ordinary reset at 176 ms | Selective hold up to 560 ms |
| --- | ---: | ---: |
| Continuing, exact whole request before the end | 0/48 | 3/48 |
| Continuing, exact by the early deadline | 0/48 | 5/48 |
| Continuing, exact final | 0/48 | 6/48 |
| Continuing, matched worker identity | 0/48 | 4/48 |
| Unrelated, exact second request before the end | 37/48 | 30/48 |
| Unrelated, exact by the early deadline | 44/48 | 38/48 |
| Unrelated, exact final | 44/48 | 38/48 |
| Unrelated, both parts clean | 42/48 | 36/48 |
| Unrelated, mixture, intrusion or shared segment | 0/48 each | 8/48 each |
| Unrelated, complete join | 0/48 | 6/48 |

All five timely gains came from two declarative scripts. Three scripts lost unrelated readings. Six of the mixtures followed declarative statements and two followed indirect requests. All eight persisted to the final reading. No direct question was extended. Nothing here estimates frequency in ordinary conversation.

## Why the decision was difficult

All 96 first decisions preceded the differing audio. The reader extended six continuing and eight unrelated prefixes. A delayed parse prevented 31 other first holds. The rest failed the syntax or clause check. A different prior audio stream or decoder schedule can change a decision even when the first clause sounds identical. Delaying a destructive reset in the only decoder risks corrupting the second request. Any future attempt to preserve context should retain an independent clean reading until the **later** words supply evidence.

All 14 holds resumed without expiry. Median extra audio was 160 ms and elapsed time was 159.7 ms. Snapshot age was 136–176 ms. All 192 decisions had tags, including 41 pending parses and the decisions outside the target gap. There were no stale extensions or freshness drops. Median stream CPU per block rose from 172.1 to 183.4 seconds. Median startup was 1.52 and 1.53 seconds. Reverse blocks 3 and 7 had peak packet slips of 25.261 and 51.896 ms. Keeping only the two forward pairs of blocks still gives three continuing gains alongside three unrelated losses and four mixtures in 24 contrasts. We retain all blocks in the main table.

The [plan digest](tables/plan.sha256) was fixed before decoding. Rechecking the private logs reproduced all published tables byte for byte. The proposed change failed both the safety and timing checks.
