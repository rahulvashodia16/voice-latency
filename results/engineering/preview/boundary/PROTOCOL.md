# Does a longer private preview mix adjacent requests?

This is a development stress test. The private reader sets `delay = question_ms` on **every** segment, including statements. The asynchronous decoder supplies no provisional punctuation to that decision. The two arms change only the reader’s reset threshold, 176 or 560 ms of received quiet. Both use the local v2 model with three threads, its normal periodic snapshots, 128 ms right padding and blank retry. There is no primary recognizer, answer generation, planner, speech gate or network service.

## Fixed contrasts

Use the two pinned clean challenge manifests. They have the same scripts in two recordings. Preserve the following labels even when the recognizer disagrees.

* **Independent requests.** Pair 8 → 9, 9 → 10 and 10 → 8 within each recording. These ask to cancel a booking, check museum closing time and convert a duration. All three stand alone. Keep the order inside each pair fixed. Test 96, 320 and 704 ms of nominal signal quiet. The middle setting falls between the reset thresholds. The other two test conditions where both should usually agree.
* **Intact requests.** Keep 1, 2, 3, 5, 6 and 7 unedited. These contain a setup, correction or qualification within a single request. The repeated digits in 7 remain in order. Exclude 4 because it depends on a previous choice.

For each recording, play all 15 cases in forward and reverse case order, with a fresh decoder for each block. The first recording uses 176, 560, 560, 176 ms and the second swaps the arms. There are 60 paired occurrences, including 24 intact and 12 independent at each gap. Each script or directed pair occurs four times per gap across recordings and directions. Count unique scripts separately. Treat the counts as descriptive because the clips and words repeat.

## Building and checking boundaries

Use linear 16 kHz mono PCM16. Locate the first and last 8 ms bins reaching 0.0025 full-scale RMS. For a splice, preserve the later of A’s annotated end and its last active bin plus up to 32 ms. Keep up to 32 ms before B’s first active bin. Fill the remaining requested gap with zeros. Never cut farther to force a requested gap. Each case has 512 ms of leading zeros, at least one second of trailing zeros and a whole number of 20 ms packets and 32 ms frames. The unmarked stream is continuous. The child receives only PCM and the arm setting. It never opens manifests or receives references, annotations, gap settings, file paths or case boundaries through the pipe.

The intended gap, number of inserted samples, energy-edge interval (`signal_gap_ms`), wall time between actual child reads of the boundary frames (`read_gap_ms`) and native reset quiet (`reset_quiet_ms`, blank if no reset there) answer different questions. A fixed energy threshold approximates speech and may miss weak material. The worker uses dynamic energy and voice activity. A native segment overlapping both edges is reported separately from a transcript that contains both requests.

The parent records each write, each live event’s arrival and one-minute host load once per second. The child buffers monotonic timestamps and a digest for the frames it actually reads. On native end yields the wrapper reads the existing quiet counter from the pinned Python generator. There is no extra decoder scheduling or frame logging to disk in the timed loop. The direct pipe omits the assisted worker’s primary queue. Apply its 160 ms start and 450 ms partial freshness limits using sent samples at receipt. Count stale events. Inspect maximum slip, packet interval, read lag, drops, CPU and load by block before attributing latency to the setting. Keep slow and empty trials. Flag compromised timing if a block slips a full packet or drops any event. Do not discard inconvenient blocks.

## Scoring fixed before inference

1. Assign each update by captured sample to exactly one occurrence. Ignore stale text. Use **one fresh update at a time** after B’s first active sample, or after onset in intact controls. Never concatenate revisions. Compare the complete ordered word sequence with the target, preserving repetitions. Case and punctuation are normalized by `preview_refresh.words`. Digits and written numbers remain distinct. The worker’s stricter `identity` match is reported separately.
2. Count a mixed update only if two distinct exclusive A anchors precede two distinct exclusive B anchors, in each reference’s order, within the same update. Anchors are all reference tokens with at least four characters that do not occur in the other request. Shared tokens and repeats cannot fill either pair. This screen can miss paraphrases and small fragments. Also report exact A+B, first mixing, mixing in the final segment, A exact before B is sent, B alone, and availability of both separately with no mixed update. A mixed update later corrected still counts once. Final means the last fresh text of the final native segment, or blank if none.
3. Report first exact arrival relative to the nominal annotated end, actual write of its packet and actual read of its frame. Keep the source sample offset separate. A hit before nominal end and a hit by +120 ms use unrounded arrival times. Show +120 ms against actual child receipt as a sensitivity check. Missing hits stay in the denominator. Pair by recording, direction and case. Report additions and removals in both directions. Positive `earlier_ms` favors 560 ms on joint hits only.
4. The primary harm signal is **new mixed occurrences at 320 ms**. The primary benefit is **new intact matches by +120 ms**. Show losses for both, inspect the other gaps and report exact standalone B losses, including when no mixture was detected. A benefit cannot establish production safety. These synthetic adjacent requests do not estimate live prevalence, cancellations, answer correctness or caller latency.

## Materialization

Run from the repository root with the existing local dependencies and model weights. Use an unused private output directory.

```sh
.venv/bin/python -B -S -m unittest discover -s tests -p test_preview_boundary.py
.venv/bin/python -B -m bench.preview_boundary .local/work/boundary-01
```

The parent freezes `plan.json` and `methods.zip` before playback. Hashes cover sources, manifests, FLACs, converted clips, scheduled streams and local weights. The child reports the VAD implementation and weights, versions and measured stream digest. Python audit hooks reject network connection, bind, DNS and send-to calls. There is no downloader.

Keep `worker.log` and `observed.jsonl` private. A failed run retains diagnostics. Never pool partial blocks. The driver checks hashes, sample counts and provenance, start events, quiet thresholds, causal timestamps, isolation, runtime consistency and paired labels before producing `blocks.csv`, `cases.csv`, `paired.csv` and `summary.csv`. Review discrepant events against the trace and preserve denominators. Publish only reviewed aggregate tables and methods as appropriate. No recognition results are implied by the pure tests.
