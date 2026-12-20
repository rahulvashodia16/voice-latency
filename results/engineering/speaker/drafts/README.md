# Primary timing diagnostic

**Test earlier, more accurate streaming recognition for private drafting on development material.** Among 15 useful but late combined replies, 11 lacked any matching full input by nominal speech end. All four that had one had already dispatched the corresponding draft. Faster permission alone leaves the opening audio problem unresolved.

## What was available

The completed primary study had 48 offers per arm. Combined had 2 useful timely, 15 useful late, 16 content or playout misses, 13 splits and 2 unrecorded. Text had 0, 20, 21, 4 and 1 respectively, plus 2 recordings without a final. Timings below use the 46 and 45 recorded finals. The historical arm lacks comparable selection and permission events.

Each row counts observations strictly before the indicated worker-clock time. Zero is scheduled playback plus marked speech length. Only the study's aligned stereo timing and review establish a hit. The final serves as a retrospective comparison target. It was unknown during recognition.

| Arm and cutoff | Raw local match | Raw primary match | Either raw | After live carry and suffix checks | Draft logged | Provider sent | Token | Permission | Opening PCM | Release and PCM |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Combined 0 ms | 8 | 8 | 14 | 16 | 12 | 12 | 2 | 0 | 1 | 0 |
| Text 0 ms | 9 | 9 | 14 | 14 | 10 | 10 | 1 | 0 | 0 | 0 |
| Combined +500 ms | 12 | 32 | 32 | 41 | 37 | 37 | 17 | 21 | 5 | 4 |
| Text +500 ms | 15 | 37 | 37 | 39 | 33 | 32 | 21 | 13 | 0 | 0 |

Raw matches use the worker's existing identity key. Primary includes selection. Effective observations apply the available selected prefix only after a continuation, with the worker's local suffix checks. A text match establishes neither a safe answer nor eligibility to play it. The script verifies unique matching drafts and tokens, contiguous non-intent provider sends, and unique matching opening submissions and PCM. One combined hit used audio submitted before the matching draft. These columns can overlap or occur out of order.

## Local preview disagreements before zero

Restricting to unsplit finals isolates local recognition from segmented input. The first applicable class wins across all raw previews before zero.

| Local class | Combined of 33 | Text of 41 |
|---|---:|---:|
| Literal final text | 3 | 6 |
| Additional existing identity matches | 4 | 3 |
| Case difference only beyond identity | 0 | 3 |
| Other token-edge punctuation difference | 2 | 2 |
| Same token count but words still differ | 10 | 10 |
| Every preview shorter | 8 | 15 |
| Longer preview without equal count | 2 | 0 |
| Preview unavailable | 4 | 2 |

Identity folds whitespace, normalizes curly apostrophes and strips terminal question marks, exclamation marks and periods. The diagnostic separately tests case and token-edge punctuation, retaining digits, internal punctuation and signs. These comparisons grant no reuse rights. Equal length does not establish a completed utterance. Of the 10 combined same-length disagreements, the source wording agreed under this diagnostic with only the primary in 6, only a local preview in 1, and neither in 3. The text counts were 6, 2 and 2. Calling every disagreement a local error would overstate the evidence.

## Planner, splits and hints

Of 33 unsplit combined finals, 20 had no matching effective input before zero, 11 sent before zero and 2 matched early but sent later. Both delayed calls had already spent eight drafts. Neither was a useful late answer. For text the counts were 27, 10 and 4, with two exhausted quotas. Unlogged quiet and admission state limit finer attribution.

Twelve of 13 combined split calls had only shorter raw local previews before zero. Carry-aware reconstruction found 3 effective early matches across either stream and 1 early send. All 13 failed eligibility. All 3 combined alternate hints occurred on splits, with private sends after zero. Text had 2 hints, one on a split. Logs omit each draft's full alternate request, so hint-specific delay is unidentified.

## What to test

Of 15 useful late combined replies, 9 had permission alone by +500 ms, 5 had neither prerequisite, and 1 had only PCM. In those 9, seven lacked a matching input at zero. Median first match was +294 ms and median paired match-to-send was 2.3 ms. At +500 ms, five awaited a first token, one had a token without synthesis submission and three awaited PCM after submission.

On fresh development calls, compare one streaming preview decoder against the existing decoder at fixed quotas and downstream settings. Track first correct complete text, actual private dispatch, opening PCM, and adjudicated useful replies heard within the specified interval. Preserve exact final request and hint validation, cancellation, split handling and permission. Check correction safety, quality and cost. This diagnosis estimates no recoverable hits and supports no release change.

## Reproduction

From the project root run `nice -n 18 python3 -I -B results/engineering/speaker/drafts/diagnose.py`. The script checks all 91 detailed paths against `results/engineering/speaker/diagnostics/outcomes.csv` and both arm totals against `summary.json`. It writes aggregate CSVs alongside itself. See `bench/path_analysis.py`, `workers/adaptive.py`, `workers/turn_policy.py`, and the study's protocol and eligibility rules for the event definitions.
