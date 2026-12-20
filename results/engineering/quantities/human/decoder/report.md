# Human cardinal recognition

The reference values and units were assigned from public FLEURS labels before replay. Each row uses the complete set of recordings. Amount checks the selected number. Quantity also requires its associated unit. Protected adds modifiers, polarity, comparisons and the full number sequence.

| Condition | N | Amount | Quantity | Protected | Single protected | Target omitted | Changed | Extra number | Unit error | Polarity error |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| small/linear/d8 | 48 | 47 | 45 | 43 | 43 | 1 | 0 | 0 | 2 | 0 |
| small/linear/d0 | 48 | 46 | 44 | 43 | 43 | 2 | 0 | 0 | 2 | 0 |
| small/PCMU/d0 | 48 | 41 | 39 | 38 | 38 | 7 | 0 | 0 | 2 | 1 |
| small/PCMU/d8 | 48 | 46 | 44 | 43 | 43 | 2 | 0 | 0 | 2 | 0 |
| v2/linear/d8 | 48 | 48 | 46 | 44 | 44 | 0 | 0 | 1 | 2 | 0 |
| v2/linear/d0 | 48 | 47 | 47 | 45 | 45 | 1 | 0 | 1 | 0 | 0 |
| v2/PCMU/d0 | 48 | 38 | 37 | 34 | 34 | 10 | 0 | 1 | 1 | 1 |
| v2/PCMU/d8 | 48 | 47 | 47 | 46 | 46 | 1 | 0 | 0 | 0 | 0 |

## Sensitivity to target repetition

| Condition | Equal-value protected | Sole-cardinal protected | Additional-cardinal protected | Missing | Empty | Split | Failed |
|---|---:|---:|---:|---:|---:|---:|---:|
| small/linear/d8 | 84.8% | 30/33 | 13/15 | 0 | 0 | 0 | 0 |
| small/linear/d0 | 84.8% | 30/33 | 13/15 | 0 | 1 | 0 | 0 |
| small/PCMU/d0 | 70.5% | 27/33 | 11/15 | 0 | 6 | 0 | 0 |
| small/PCMU/d8 | 79.1% | 31/33 | 12/15 | 0 | 1 | 0 | 0 |
| v2/linear/d8 | 85.0% | 31/33 | 13/15 | 0 | 0 | 0 | 0 |
| v2/linear/d0 | 93.6% | 31/33 | 14/15 | 0 | 1 | 0 | 0 |
| v2/PCMU/d0 | 58.0% | 24/33 | 10/15 | 0 | 10 | 0 | 0 |
| v2/PCMU/d8 | 88.2% | 33/33 | 13/15 | 0 | 1 | 0 | 0 |

## Paired comparisons

Every comparison uses small/PCMU/d0 as the baseline. Wins and losses compare complete protected recognition on matched source recordings. The two-sided paired sign test is descriptive because speaking voices and quantities may recur.

| Alternative | Pairs | Wins | Losses | Ties | Sign test p |
|---|---:|---:|---:|---:|---:|
| small/linear/d8 | 48 | 6 | 1 | 41 | 0.125 |
| small/linear/d0 | 48 | 5 | 0 | 43 | 0.0625 |
| small/PCMU/d8 | 48 | 5 | 0 | 43 | 0.0625 |
| v2/linear/d8 | 48 | 7 | 1 | 40 | 0.070312 |
| v2/linear/d0 | 48 | 7 | 0 | 41 | 0.015625 |
| v2/PCMU/d0 | 48 | 2 | 6 | 40 | 0.28906 |
| v2/PCMU/d8 | 48 | 8 | 0 | 40 | 0.0078125 |

## Interpretation

A split transcript can retain the quantity after joining segments. Single protected requires exactly one final. Multiple error indicators can refer to the same recording. A terminal failure cannot count as success. All exposures are diagnostic. The label end_ms marks the file boundary and is never used to estimate speech-end latency.

The source is English read speech from Google FLEURS. Earlier sentence IDs, takes and PCM have been excluded. Speaker independence and training overlap are unknown. The corpus has many repetitions of two. Avoid conclusions about live conversations, Indian English, real telephone transport or population performance.

Local full-window decoding has one output per completed recording, with no streaming end-of-turn measurement.
