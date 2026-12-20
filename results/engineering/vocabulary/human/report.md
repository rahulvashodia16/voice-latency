# FLEURS territory recognition

The denominator includes every paired recording. Each cell shows disabled → enabled counts. Strict recognition joins all final transcripts in order. A split can preserve a name while failing the single-final check.

| Set | Pairs | Strict | Wins / losses | Strict with one final | No final | Empty | Split | Extra catalog | Other extra territory |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Covered places | 34 | 34 → 34 | 0 / 0 | 34 → 34 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| Other territories | 8 | 8 → 8 | 0 / 0 | 8 → 8 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| Numbers | 8 | 8 → 8 | 0 / 0 | 8 → 8 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| All controls | 16 | 16 → 16 | 0 / 0 | 16 → 16 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| All clips | 50 | 50 → 50 | 0 / 0 | 50 → 50 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| RMS below −50 dBFS | 13 | 13 → 13 | 0 / 0 | 13 → 13 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |
| Other levels | 37 | 37 → 37 | 0 / 0 | 37 → 37 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 | 0 → 0 |

Across 22 distinct covered names, the equal-name average changed from 100.0% to 100.0%. The two-sided paired sign test on discordant covered recordings gives p = 1. This is descriptive because names and readers may repeat.

Across all clips, normalized word error rate changed from 6.22% to 6.12%. The enabled transcript introduced extra catalog names on 0 controls relative to the disabled transcript.

## Independent blind judgments

| Set | Correct field | Harmful assertion | Added entity |
|---|---:|---:|---:|
| Covered places | 34 → 34 | 9 → 9 | 4 → 4 |
| Other territories | 8 → 8 | 1 → 1 | 1 → 1 |
| Numbers | 8 → 8 | 0 → 1 | 0 → 0 |
| All controls | 16 → 16 | 1 → 2 | 1 → 1 |
| All clips | 50 → 50 | 10 → 11 | 5 → 5 |

## Replay diagnostics

| Measure | Condition | Count | Median ms | p95 ms |
|---|---|---:|---:|---:|
| Setup | disabled | 50 | 204.95 | 541.9 |
| Setup | enabled | 50 | 285.55 | 639.4 |
| Setup | enabled minus disabled | 50 | 81.1 | 262.5 |
| Configuration | enabled | 50 | 77.0 | 85 |
| Final after marked speech | disabled | 50 | 957.73 | 1734.14 |
| Final after marked speech | enabled | 50 | 986.37 | 1740.84 |
| Final after marked speech | enabled minus disabled | 50 | 5.87 | 76.86 |
| Peak send slip | disabled | 50 | 83.23 | 276.17 |
| Peak send slip | enabled | 50 | 77.545 | 252.7 |
| Peak send slip | enabled minus disabled | 50 | -26.08 | 216.31 |

Negative final delays occurred on 0 → 0 offers. Send slip exceeded 40 ms on 40 → 33. Uncertain closes occurred on 0 → 0. Reported model labels differed within 0 pairs.

Final delay subtracts the lead and independent exclusive speech end from a single final event. Negative values are retained. Paired timing uses only recordings with both measurements. These diagnostics exclude answer generation and playback.

This small public English read-speech panel uses corpus labels. Model exposure to the corpus and speaker overlap are unknown. Quiet recordings remain in the totals. These results cannot establish effects on live calls, spontaneous speech or Indian English.

Google FLEURS by Conneau et al. is distributed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Audio was selected, renamed and quantized to PCM16. Territory data are from Unicode CLDR 47 under Unicode License v3. See the accompanying source and license notes.
