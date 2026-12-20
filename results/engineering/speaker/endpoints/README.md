# Primary endpoint audit

**Three of four paired useful losses** occurred in ten pairs with a single answered end in text and a split in combined. Eight of these combined calls started with a provider-reported manual end. Six combined returns met all listening criteria versus three text returns, but all ten combined returns were late and failed the single-final rule. Among 31 single-to-single pairs there was one further loss. Two silent text calls yielded one useful gain. The remaining five pairs had a split or missing recording on both sides.

## Every scheduled offer

Each arm has 24 source units × two workers. Events cover recordings only. A split has multiple provider ends. Combined changed both manual ending and private audio. Overlap also changed recognition and policy. The comparisons cannot isolate causal effects.

| Count | Text | Combined | Overlap |
|---|---:|---:|---:|
| Scheduled / recorded / timed | 48 / 47 / 45 | 48 / 46 / 46 | 48 / 47 / 47 |
| One / two / three provider ends | 43 / 4 / 0 | 33 / 11 / 2 | 33 / 10 / 4 |
| Split calls, LiveKit / Pipecat | 2 / 2 | 5 / 8 | 7 / 7 |
| ForceEndTurn requests / calls with a request | 0 / 0 | 51 / 39 | 65 / 47 |
| Provider ends, manual / model / timeout | 0 / 50 / 1 | 45 / 16 / 0 | 58 / 7 / 0 |
| Superseded ends, manual / model | 0 / 4 | 11 / 4 | 17 / 1 |
| Continuations / same-turn resumptions | 4 / 44 | 15 / 17 | 19 / 7 |
| Selections / permissions / confirmations | 51 / 47 / 45 | 61 / 48 / 46 | unlogged |
| SDK finals / answer events / released phrases | 45 / 45 / 55 | 46 / 46 / 58 | 47 / 47 / 54 |
| All listening criteria met on splits | 3 / 4 | 8 / 13 | 8 / 14 |
| Eligible useful / useful in time | 20 / 0 | 17 / 2 | 24 / 3 |

## How the split happened

A command can race incoming recognition. Six combined and seven overlap requests were followed by a model end. The command has no turn identifier. We use provider trigger type for attribution. In combined, all 51 logged requests met the logged quiet and decoded-coverage checks. During 29 request-to-trigger windows the primary logged another interim or eager update. Twelve requests preceded a superseded end. At seven of those selections the microphone had already detected a restart 10–220 ms beyond the request's input position. Six of those ends were manual and one was model-driven. A covered pause can still be internal to the question.

On a new primary onset before confirmation, the adaptive worker cancels prior work and carries the provisional text forward. Every one of the 19 superseded adaptive selections became a strict prefix of its successor. Four obtained permission for private work, none reached confirmation or release. Overlap logged one continuation beyond its 18 superseded ends and lacks selection telemetry. The two recorded silences were both text calls. Each abandoned a selection for acoustic resumption after 3.00–3.13 s with no permission or SDK final. One provisional transcript matched the normalized reference exactly. The traces cannot resolve whether the detector heard a real continuation.

Each of 31 split calls across ten source units had one SDK final and one answer event. Of 138 answered calls, 29 released several phrases. No answer repeated an identical logged phrase. Joined phrases matched each logged answer after normalization. Zero aligned starts were premature. Logs cannot establish audible completeness, repetition or safety. All splits remain misses.

## Words and time

Measured SDK requests had 75, 75 and 84 word edits against 497, 512 and 520 reference words in column order. Tied optimal alignments allow 8–10, 6–8 and 8–10 reference deletions. Splits accounted for 0, 2 and 3 deletions respectively across two affected source units. No measured request was a strict normalized prefix of its reference. This leaves recognition or boundary errors possible without identifying any command as the cause.

| Median ms | Text | Combined | Overlap |
|---|---:|---:|---:|
| Split first / last provider end, worker clock | −1,259 / 955 | −1,911 / 604 | −1,578 / 481 |
| Caller gap, one answered end / split | 1,317 / 1,381 | 1,029 / 1,167 | 788 / 972 |

Worker times use the nominal scheduled speech end. Only the aligned return measures caller latency. Even the fastest combined split took 655 ms. The published SDK-only sensitivity adds zero, zero and two timely hits respectively. It grants no primary credit.

## Separate development work

Test continuity through internal pauses, revisions, final words and uncertain restarts on new development dialogue. Track request-to-trigger races, coverage, suppressed private work, abandoned turns and bounded safe recovery. Keep permission, confirmation, acoustic vetoes and the single-final rule. Freeze before fresh matched evaluation. Require better paired timely usefulness with a positive lower bound, no useful loss on either worker, no safety or quality regression, matched-load delay and gap checks, and verified cost per timely success no higher than text.

Reproduce from the repository root using `umask 077` followed by `nice -n 18 python3 -IB results/engineering/speaker/endpoints/audit.py`. The script reconciles 144 adjudications and their word diagnostics, 140 JSON recordings and the published aggregates. It reads no audio and performs no new scoring. See `counts.json` for denominators and grouped values. Definitions follow `results/engineering/{PROTOCOL,ELIGIBILITY}.md`, `bench/{study_report,study_paths,path_analysis}.py`, and `workers/{adaptive,voice_input,turn_policy}.py`.

