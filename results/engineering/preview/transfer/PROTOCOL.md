# Does an identical pause preserve useful context and also carry it into unrelated questions?

This offline development test pairs each prefix with two different questions. One needs the earlier words. The other asks about an unrelated subject. At the private decoder's first reset opportunity the future question is unavailable. Any advantage for one interpretation may carry a cost for the other. No outcome here authorizes an answer or speech.

[Driver](../../../../bench/preview_transfer.py) · [Synthetic checks](../../../../tests/test_preview_transfer.py) · [Selective rule](../selective/PROTOCOL.md) · [Boundary scoring](../boundary/PROTOCOL.md)

## Fixed inputs and contrasts

Use the 12 supplied triples in order, SHA-256 `f3e343ab5fceedaca36393e9c21af7875bbce2c96bd40fad98817e6ffd19b8ad`. Items 1–6 are declarative, 7–9 are indirect requests and 10–12 are direct questions. Preserve every word, punctuation mark, label and failed recognition. Use all items in both conditions, without selecting examples based on grammar or recognition.

For each of Karen and Rishi, render each prefix A once and each suffix B separately at 158 words per minute with the existing macOS `say` WAV writer. Keep the 72 original clean mono 16 kHz PCM16 files private. Complete the final 8 ms bin with zeros. Mark the first and last bins reaching 0.0025 full-scale RMS. Use the end of B's last active bin for retrospective timing. Preserve up to 32 ms after A's last bin and before B's first active bin. Insert just enough zeros for exactly 5,120 samples (320 ms) between these edges. Reject a different gap. The threshold approximates speech and can miss weak phonemes.

Both versions reuse the same A and the same amount of measured quiet. Retained subthreshold B samples can differ in the final 32 ms. Check and hash byte equality through A's end plus 288 ms, including the case lead. Count a selective decision as `prefix_only` only from A's end through that common cut and strictly before the sender writes any packet extending beyond the cut. Report full-gap byte equality separately in `contrasts.csv`. A late or absent decision stays in the data. Distinguish a missing decision from a decision against extending. Different histories, recurrent VAD state, scheduling and recognition can produce different decisions even with an identical local prefix. A difference cannot demonstrate foresight.

## Eight blocks

In the first half, play items 1 through 12, alternating dependent then separate. In the second half repeat the item order with the opposite suffix. Reverse all 24 cases in the second pass, keeping A before B in each case. Retain the boundary scheduler's 512 ms lead, at least one second of trailing zeros and alignment to whole 20 ms packets and 32 ms native frames.

| Voice | Forward block order | Reverse block order |
| --- | --- | --- |
| Karen | 176, selective | selective, 176 |
| Rishi | selective, 176 | 176, selective |

Use fresh processes from the pinned selective study, with v2, three decoder threads, Silero VAD, 128 ms right padding and blank retry. The control resets at 176 ms. The candidate can extend once to 560 ms under the unchanged syntax and freshness checks. Only the arm and continuous unmarked paced PCM reach the child. Labels, files, references, annotations and timing targets remain in the parent. There is no primary service, network call, answer model, speech output or runtime change.

## Outcomes fixed before playback

Assign updates by captured sample. Apply the existing 160 ms start and 450 ms partial freshness filters. Use one fresh update captured after B's onset, with the entire ordered lexical sequence including repetitions. Normalize case and punctuation with `preview_refresh.words`. Never join revisions. Also report the stricter worker identity match.

* **Dependent benefit** is a new exact A+B by +120 ms. Count removals separately. B alone fails this target.
* **Separate harm** is a new mixed update or a lost exact standalone B by +120 ms. Report these separately, including cases with both. A mixture requires two distinct A-exclusive words followed by two distinct B-exclusive words in the respective reference orders in one update. Exclusive words have at least four characters and never occur in the other reference. A broader intrusion screen counts even one A-exclusive word in a fresh post-onset update, including an A-only revision. Report both screens again on the final reading. A corrected mixture still counts.
* **Other checks** include exact matches at any time, before B ends, by +120 ms relative to actual child receipt, and at the final fresh update of the final native segment. A missing final reading fails. Report standalone B, shared acoustic segments, gap resets, A exact before B is sent, and both parts separately exact without any mixture. Treat A+B and anchor retention as expected on dependent cases. Interpret mixture and intrusion as risks only on separate cases.

Compute early (<0) and by120 (≤120 ms) from unrounded arrival time against nominal B end. Keep actual send, read and captured sample offsets separate. Show gains and losses by voice, direction, item and prefix class. A positive `earlier_ms` favors selective on joint hits only. The 192 case rows yield 96 matched arm pairs, 48 per condition, and 48 within-prefix contrasts. A contrast delta is selective minus control for the same item, voice, order and suffix. Inspect whether a dependent gain coincides with a separate loss or mixture for its exact counterpart. The four occurrences per item repeat the same words, so report unique scripts and avoid population or statistical independence claims.

## Interpretation and audit

Report all extensions, including those outside the target gap. Distinguish resumed and expired holds. Measure extra received audio from decision to stop and elapsed wall time to the stop frame's read. Record pending decisions, missing tags, snapshot sender age, process and parser CPU, startup, median one-minute host load, peak packet slip, read delay, packet interval and drops. Flag any slip of at least 20 ms, any freshness drop and any extension with sender age over 450 ms. Keep flagged blocks and separate timing concerns from lexical findings.

A clean transfer requires a dependent by120 gain with no dependent by120 loss, no new separate mixture, intrusion or shared segment, no lost separate by120, final exact or clean pair, and no flagged timing or freshness issue. Disclose each failure even if aggregate gains dominate. The screen tests private recognition only. It cannot establish safe live turn-taking, answer quality, caller latency or prevalence.

Before inference, freeze the planned blocks, WAV and PCM digests, common-prefix digests, paced stream hashes, runtime settings, executable and weight hashes, and deterministic source archive under a plan SHA-256. After collection, rebuild the plan and audit every child stream, frame clock, native reset, selective decision, schedule, paired occurrence and runtime fingerprint. An incomplete run cannot yield a verified table. Preserve failed directories. Keep WAVs, logs, raw observations and recognized text private.

## Reproduction

From the repository root on the prepared Mac, use the fixed input at `.local/work/hr-split-14/items.json` and a fresh private destination. Run `.venv/bin/python -B -m bench.preview_transfer --check` to inspect the recipe without synthesis, decoding or playback. Prepare the destination with `--prepare DEST`, independently record the printed plan digest, then run `--play DEST --plan-sha256 DIGEST`. Use `--verify DEST --plan-sha256 DIGEST` to recompute the plan and compare every published table byte for byte from saved private material without starting a worker or renderer. Review only the contents of `DEST/public/` for sharing.
