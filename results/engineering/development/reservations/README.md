# Does checking the budget delay the first word?

**Keep a fresh, atomic budget check.** An earlier analysis found a small scheduling cost. Even an optimistic model put just one late turn within reach of the raw half-second mark. No extra turn counts as a success.

[Calls](calls.csv) · [All 100 turns](turns.csv) · [761 submission intervals](spans.csv) · [Aggregate measurements](summary.txt) · [Diagnostic](diagnostic.py) · [Budget regression tests](../../../../tests/test_cloud_reservation.py)

## What the earlier worker recorded

The [ten development calls](calls.csv) cover a loaded repeat of the repair conversation and two comparisons between Flash and local Phonon speech across the two frameworks. A 20 ms worker timer logged its worst slip and the time it observed that slip. Subtracting one from the other estimates when the callback came due. Other events between those points indicate possible contention. They cannot identify its cause.

On the loaded LiveKit call, the worst slip was 317 ms, during turn three after the answer started. Pipecat's 180 ms peak fell between the voice submission and the first prepared audio on turn seven. Removing all 180 ms from the measured gap would still leave about 1.21 seconds. Neither peak overlapped a budget reservation. In the other eight calls, the largest slips ranged from 5.28 to 10.15 ms. Seven of those eight peaks overlapped a reservation by 3.79 to 6.48 ms. These are selected maxima.

Require three consecutive trace events with matching provider and permit. The interval from `permit_begin` to `generation_sent` or `synthesis_input` includes a trace write, request sizing, checks and synchronous reservation. The interval to `provider_sent` includes another trace write and the socket submission. Host scheduling can affect both. For the eight voice comparison calls, median and p95 for the first interval were 2.65 and 4.55 ms for OpenAI and 2.69 and 5.56 ms for ElevenLabs. Across 443 identifiable adjacent writer starts, the preceding wait for scheduling and admission had a median of 0.75 ms.

## Could that change the result?

Compare integer caller samples against the original 500 ms cutoff. The 100 raw gaps reproduce the stored results at their published precision. Even removing every reservation interval through first output, including unrelated drafts and work during caller speech, puts just three of 83 late turns in range. All three used local speech.

Narrow the hypothetical saving to the uniquely matched writer and Flash phrase when applicable. Assume every nanosecond saved brings prepared speech forward. Limit that benefit by the time between actual release permission and the prepared voice. This generous assumption leaves everything else unchanged. Permission left no opportunity in 13 cases.

| Group | Late turns | Median after writer submission to first text | Median from voice submission to ready | Median potential saving | Possible crossings |
| --- | ---: | ---: | ---: | ---: | ---: |
| Loaded repeat | 20 | 407 ms | 202 ms | 5.92 ms | 0 |
| Flash | 34 | 273 ms | 195 ms | 5.57 ms | 0 |
| Phonon | 29 | 317 ms | 22 ms | 2.33 ms | 1 |

That last recording missed the raw deadline by 16 samples at 48 kHz, or one third of a millisecond. It still needs a valid speech mark and a correct, clearly spoken reply under the ordinary uncertainty test.

## Transaction experiment

The changed [meter](../../../../control/budget.py) requests only the provider being charged. It holds the writer lock from before reading the total until after inserting the reservation. It keeps each cap, existing database triggers, token settlement and conservative accounting for abandoned work. No balance cache. The worker also records elapsed time and thread CPU around synchronous operations. Fields can overlap and should not be summed.

The [comparison](reserve.py) loads the two checked versions of the meter from the [source bundle](../handoff/proof/changes.zip). It creates two new temporary databases with the same independent cap triggers and 18,355 artificial one-unit transactions. Only the earlier total entry counts by provider are used. Shuffle provider order per block, reverse which implementation goes first in balanced groups of four and check that the row counts and final balances agree. Exclude four warm-up blocks. The next 100 blocks time every committed reservation on this Mac without any competing writer. This experiment never opens a real account database.

| Provider | Earlier median / p95 ms | Single provider median / p95 ms |
| --- | ---: | ---: |
| Deepgram | 2.48 / 3.50 | 1.10 / 1.63 |
| ElevenLabs | 2.56 / 3.53 | 1.11 / 1.94 |
| OpenAI | 2.69 / 3.66 | 1.37 / 2.29 |

[All 600 timed reservations](ledger.csv) used SQLite 3.55.0. Replaying the [original calls](diagnostic.py) reproduced the three earlier tables and the aggregate measurements byte for byte. Each experiment used a different clock and workload. The new query still scans rows. File system latency, competing callers and ledger growth can all affect subsequent reservations.

~~~sh
d=results/engineering/development/reservations
.venv/bin/python -BI "$d/reserve.py" "$d/ledger.csv" --read
.venv/bin/python -BI "$d/reserve.py" "$(mktemp -d)/new.csv"
~~~

