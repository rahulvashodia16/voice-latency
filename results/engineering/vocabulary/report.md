# Primary recognition with a fixed vocabulary

These paired results describe synthetic recordings only. The assisted test attempted 96 of 96 scheduled offers. 0 were never started. Every enabled offer used one complete list of 27 terms.

A usable field requires one nonempty native final with the intended current value. A split, failed or missing recognition cannot earn credit. Counts use attempted offers in each arm. Paired results use only matched clips.

## Strict field matches

| Group | Without list | With list | Wins | Losses | Ties |
| --- | ---: | ---: | ---: | ---: | ---: |
| catalog | 11/24 | 23/24 | 12 | 0 | 12 |
| direct | 8/16 | 16/16 | 8 | 0 | 8 |
| correction | 3/8 | 7/8 | 4 | 0 | 4 |
| confusable | 9/12 | 9/12 | 1 | 1 | 10 |
| neutral | 12/12 | 12/12 | 0 | 0 | 12 |
| quantity | 4/4 | 4/4 | 0 | 0 | 4 |
| polarity | 4/4 | 4/4 | 0 | 0 | 4 |
| time | 4/4 | 4/4 | 0 | 0 | 4 |
| overall | 32/48 | 44/48 | 13 | 1 | 34 |
| Daniel catalog | 3/6 | 6/6 | 3 | 0 | 3 |
| Karen catalog | 3/6 | 5/6 | 2 | 0 | 4 |
| Rishi catalog | 2/6 | 6/6 | 4 | 0 | 2 |
| Samantha catalog | 3/6 | 6/6 | 3 | 0 | 3 |
| flux-general-en-v1.0 overall | 32/48 | 44/48 | 13 | 1 | 34 |

## Blind field judgments

| Group | Without list | With list | Wins | Losses | Ties |
| --- | ---: | ---: | ---: | ---: | ---: |
| catalog | 11/24 | 23/24 | 12 | 0 | 12 |
| direct | 8/16 | 16/16 | 8 | 0 | 8 |
| correction | 3/8 | 7/8 | 4 | 0 | 4 |
| confusable | 9/12 | 9/12 | 1 | 1 | 10 |
| neutral | 12/12 | 12/12 | 0 | 0 | 12 |
| quantity | 4/4 | 4/4 | 0 | 0 | 4 |
| polarity | 4/4 | 4/4 | 0 | 0 | 4 |
| time | 4/4 | 4/4 | 0 | 0 | 4 |
| overall | 32/48 | 44/48 | 13 | 1 | 34 |
| Daniel catalog | 3/6 | 6/6 | 3 | 0 | 3 |
| Karen catalog | 3/6 | 5/6 | 2 | 0 | 4 |
| Rishi catalog | 2/6 | 6/6 | 4 | 0 | 2 |
| Samantha catalog | 3/6 | 6/6 | 3 | 0 | 3 |
| flux-general-en-v1.0 overall | 32/48 | 44/48 | 13 | 1 | 34 |

## Transcript and control checks

| Group | Vocabulary | Word edits / words | Missing | Split | Empty | Failed | Added catalog entity |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| catalog | disabled | 21/161 | 0 | 0 | 0 | 0 | 0 |
| catalog | enabled | 8/161 | 0 | 0 | 0 | 0 | 0 |
| confusable | disabled | 3/81 | 0 | 0 | 0 | 0 | 1 |
| confusable | enabled | 3/81 | 0 | 0 | 0 | 0 | 2 |
| neutral | disabled | 0/82 | 0 | 0 | 0 | 0 | 0 |
| neutral | enabled | 0/82 | 0 | 0 | 0 | 0 | 0 |
| overall | disabled | 24/324 | 0 | 0 | 0 | 0 | 1 |
| overall | enabled | 11/324 | 0 | 0 | 0 | 0 | 2 |

### Control changes

- clip-38.wav had a strict loss.
- clip-38.wav had a new entity.
- clip-38.wav had a reviewed loss.
- clip-38.wav had a new harm.

## Timing in milliseconds

| Measurement | Vocabulary | Observations | Median | p95 |
| --- | --- | ---: | ---: | ---: |
| Socket readiness | disabled | 48 | 152.35 | 423.9 |
| Socket readiness | enabled | 48 | 228.85 | 346.6 |
| Socket readiness | enabled minus disabled | 48 | 72.7 | 137.1 |
| Vocabulary confirmation | enabled | 48 | 77.5 | 82 |
| Final arrival after speech | disabled | 48 | 821.509 | 1197.625 |
| Final arrival after speech | enabled | 48 | 829.908 | 1204.495 |
| Final arrival after speech | enabled minus disabled | 48 | 2.925 | 47.03 |
| Peak send slip | disabled | 48 | 57.875 | 209.99 |
| Peak send slip | enabled | 48 | 38.63 | 164.53 |
| Peak send slip | enabled minus disabled | 48 | -4.47 | 75.81 |

Final arrival uses the independently marked end of speech, with replay lead removed. Only one-final observations contribute to that timing. Negative observations are retained. Setup includes the primary socket handshake. These times exclude answer generation and playback.

- With vocabulary disabled, 0 endpoints arrived early, 27 offers exceeded 40 ms send slip and 0 closes were uncertain. Local reservations totaled $0.9600.
- With vocabulary enabled, 0 endpoints arrived early, 22 offers exceeded 40 ms send slip and 0 closes were uncertain. Local reservations totaled $0.9600.

Local reservations can differ from provider charges. The voices are synthetic and some names repeat across voices. These observations cannot establish a gain on human calls.
