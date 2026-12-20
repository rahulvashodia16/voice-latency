# Human cardinal recognition

The reference values and units were assigned from public FLEURS labels before replay. Each row uses the complete set of recordings. Amount checks the selected number. Quantity also requires its associated unit. Protected adds modifiers, polarity, comparisons and the full number sequence.

| Condition | N | Amount | Quantity | Protected | Single protected | Target omitted | Changed | Extra number | Unit error | Polarity error |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| in/phone | 48 | 44 | 44 | 43 | 39 | 4 | 0 | 0 | 0 | 0 |
| in/wide | 48 | 45 | 44 | 43 | 41 | 3 | 0 | 0 | 1 | 0 |

## Sensitivity to target repetition

| Condition | Equal-value protected | Sole-cardinal protected | Additional-cardinal protected | Missing | Empty | Split | Failed |
|---|---:|---:|---:|---:|---:|---:|---:|
| in/phone | 86.2% | 30/33 | 13/15 | 3 | 0 | 4 | 1 |
| in/wide | 86.2% | 30/33 | 13/15 | 3 | 0 | 2 | 1 |

## Paired comparisons

Every comparison uses in/phone as the baseline. Wins and losses compare complete protected recognition on matched source recordings. The two-sided paired sign test is descriptive because speaking voices and quantities may recur.

| Alternative | Pairs | Wins | Losses | Ties | Sign test p |
|---|---:|---:|---:|---:|---:|
| in/wide | 48 | 1 | 1 | 46 | 1 |

## Interpretation

A split transcript can retain the quantity after joining segments. Single protected requires exactly one final. Multiple error indicators can refer to the same recording. A terminal failure cannot count as success. All exposures are diagnostic. The label end_ms marks the file boundary and is never used to estimate speech-end latency.

The source is English read speech from Google FLEURS. Earlier sentence IDs, takes and PCM have been excluded. Speaker independence and training overlap are unknown. The corpus has many repetitions of two. Avoid conclusions about live conversations, Indian English, real telephone transport or population performance.
