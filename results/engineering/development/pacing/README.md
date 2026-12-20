# Private draft timing on development calls

Reproduce from the repository root after applying both planner changes.

```sh
.venv/bin/python -m bench.draft_pacing
.venv/bin/python -m unittest discover -s tests -p 'test_draft_*.py'
```

This exploratory screen estimates the start of the exact request ultimately selected by the primary recognizer. A negative time places that start before the nominal caller end on the worker clock. It does not measure caller audio, answer correctness, spend, or end-to-end success. The policies were developed on these same traces. Repeated prompts and workers limit generalization.

## Coverage

Of 200 offered turns in the development index, 181 have a single matching final and a reproducible request. Four lacked recordings, four had missing or ambiguous final alignment, seven logged an alternative hearing and four produced different evidence during replay. See `coverage.csv`. No eligible final has four words. The short-request tests are synthetic.

## Timing estimates

With eight private drafts available and no simulated quiet or lane pressure, pacing moved estimated starts before the nominal end from 90 to 99. Starts earlier than −120 ms rose from 61 to 69. Estimated text starts fell from 905 to 837. Thirteen turns advanced at least 75 ms and none slipped that much. Four-word local starts fell from 114 to 85 across 24 changed turns. See `timing.csv` for the paired estimates by run, worker and one-based turn.

`scenarios.csv` separates the prior policy, pacing alone, refusal rollback alone and both changes. Every delta compares with the prior policy in the same scenario. Pacing spaces short local revisions while the primary transcript is progressing. Rollback restores the previous pacing clock when the controller declines a private request before submission. The latter has no effect without lane pressure.

| Assumed lane occupancy | Prior starts before end | Pacing only | Rollback only | Both | Both earlier / later by ≥75 ms |
|---|---:|---:|---:|---:|---:|
| 350 ms | 90 | 99 | 90 | 99 | 13 / 1 |
| 550 ms | 91 | 97 | 91 | 97 | 9 / 4 |
| 800 ms | 88 | 92 | 88 | 92 | 15 / 7 |
| 1,000 ms | 81 | 86 | 82 | 87 | 15 / 9 |

These are sensitivity estimates with eight private drafts. Some requests started later under pressure. The CSV also includes smaller draft budgets.

## Replay assumptions

- Recognition observations arrive in recorded order. The final determines eligibility and the comparison target. Launch decisions use only the planner state at each event. Final word scores are omitted consistently with the earlier draft-budget screen.
- Text starts count private answer drafts and selection fallbacks across all segments. Intent requests affect simulated occupancy and are excluded from the start counts. A split clears the candidate cache while preserving both the private draft quota and the two speculative intent requests allowed over a whole turn.
- The unloaded replay supplies zero quiet and immediate provider completion. Stress scenarios assume quiet starts 50 ms after the nominal caller end, with no internal pauses. This artificial timing belongs only to the simulation.
- Each simulated text or intent lane remains occupied until its assumed terminal time, including after supersession or a split. Four pending requests block a new private draft. Selection bypasses this gate. The simulation starts each offered turn with no outstanding lanes and omits socket timeouts, provider errors, scheduling jitter and cross-turn load.
- Only the worker's primary final can authorize an answer. Changes in launch timing do not guarantee the same generated text or earlier returned speech.
