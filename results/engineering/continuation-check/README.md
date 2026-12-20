# Agreement can hide a quiet correction

In two cases both local models repeated the **correct original words after the caller had added speech**. The acoustic check caught both. A fresh transcript agreeing with the old request cannot by itself authorize a withheld answer.

[Setup and hashes](plan.json) · [Counts](summary.csv) · [240 observations](detail.csv) · [Reproduce](../../../bench/continuation_check.py)

## What was tested

Each of 20 clean development recordings supplied a prefix. Only the renderer’s fixed end padding was removed to a 10 ms frame boundary. Two Parakeet models, v2 and v3, each heard the prefix, the full recording extended by 1.6 seconds and the extension alone. An isolated correction fragment from each synthetic voice, 370 or 420 ms, was reused across its ten questions. Added speech came at the original amplitude or 1/32 amplitude after zero or 100 ms. Silence and a 30 ms artificial burst were controls. Acoustic activity was evaluated at the prefix and retrospectively after the whole window. This was a separate run from the [audio-only checks](../RELIABILITY.md#a-continuation-without-words).

| Extension, 20 per row | v2 words unchanged | v3 words unchanged | Both still support the earlier v2 reading¹ | Separate acoustic restart | Acoustic veto at either evaluation² |
| --- | ---: | ---: | ---: | ---: | ---: |
| Silence | 20 | 19 | 19 | 0 | 0 |
| Brief burst | 20 | 20 | 19 | 20 | 20 |
| Speech immediately | 0 | 0 | 0 | 0 | 20 |
| Quiet speech immediately | 4 | 5 | 2 | 0 | 20 |
| Speech after 100 ms | 0 | 0 | 0 | 7 | 20 |
| Quiet speech after 100 ms | 1 | 0 | 0 | 20 | 20 |

¹ Requires both models to have agreed on that earlier reading in the silence control. Taking v3 as the earlier reading gives the same counts. Fifteen of 20 clean prefix readings per model matched the original normalized words.

² The immediate and retrospective checks agreed on every row. The burst is a false alarm. There were 53 speech extensions where no restart was detected. The detector still noticed the added activity. Waiting for a distinct new onset would miss all 53.

For both hidden corrections a separate decode of the extension gave a lexical warning. The timestamp of the last lexical token in the full decode gave none. On clean audio a timestamp rule would also flag eight of the 19 agreements. A different choice of noise, timing, voice or words could fool all of these checks. No recovery was enabled from this experiment, and the 120 windows shared between models are repeated stress cases. No provider or live answer was involved.

```sh
workers/pipecat/.venv/bin/python -B -m bench.continuation_check OUT
```

