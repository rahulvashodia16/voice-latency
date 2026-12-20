# Independent evaluation plan

Written on 19 December 2026 before sending either independent set to a worker. The previous cloud, tier, on-device, challenge and pilot recordings are development evidence. Development can change the candidate. Once the first independent call starts, freeze the candidate for both independent sets. Never exchange an independent result for a better rerun.

## What the caller hears

The target is a **useful new reply** on the returned channel with a sample gap of at least zero and strictly less than 500 ms from the last sound of the complete request. The answer must start directly, remain correct, include every requested part, honor corrections, and avoid unsupported claims or actions. An unsupported premise calls for a correction. A request for clarification must be necessary. Tones, acknowledgments, backchannels, fragments, coughs, repetitions and unrelated answers get no credit. Intentional interruption is a separate dialogue test. Judge only what was audible before a deliberate interruption and assess the replacement separately. Count unwanted speech during a hesitation as a failure. A deliberate listener acknowledgment during agent speech is a restraint test, outside the question-answer denominator.

Use the original [stereo timing procedure](../cloud/PROTOCOL.md). Whole-clip and independent last-half-second alignment, input hashes and recording hashes are required. Mark the end of human speech before playback using the sound and independent voice activity evidence. Keep the waveform intact. Publish original detector boundaries, revised boundaries, a conservative interval and sensitivity to a second return-energy floor of 0.010. Use integer samples at the decision boundary. The median and nearest-rank p95 describe observed nonnegative aligned starts. Use all planned offers in the primary rate, including setup failures, early starts, silence, retries, damaged audio and missing calls. Report an uncertain observation as a miss. Keep a duplicate or split answer in the record.

## Independent material

1. **Primary.** Use 24 distinct source question-speaker IDs and documents from the [SLUE-SQA-5 validation split](https://huggingface.co/datasets/asapp/slue-phase-2/tree/e2989c55a53593a8e39b8f8ebdb47ccaccbe484a/sqa5). The [selection program](../../bench/speakers.py) orders IDs by a salted digest, keeps intact single-channel 1.5 to 8 second utterances with a 120 to 600 character source paragraph, and excludes known questions and notes from the other sets. Audio and text attribution follows the [dataset card](https://huggingface.co/datasets/asapp/slue-phase-2/blob/e2989c55a53593a8e39b8f8ebdb47ccaccbe484a/README.md). Source IDs are not a biometric check of speaker identity.
2. **Additional source.** Use 24 other human recordings with distinct paragraphs from [HeySQuAD](https://huggingface.co/datasets/yijingwu/HeySQuAD_human/blob/main/README.md). The [selection program](../../bench/heldout.py) pins the revision, split, duration, context length and order. This source supplies no speaker IDs. Treat waveform-cluster intervals as descriptive only. Do not pool the two sources or select a winner from this secondary analysis.

Only the microphone and the original unabridged source paragraph (the ordinary optional call notes field) reach the agent. Every independent question starts a fresh session with empty history. The driver alone owns reference text, labels, filenames and durations. Exclude the answer spans, metadata and question from the notes field. The paragraph may naturally contain the answer. No reference-aware retrieval, training, examples, prerecorded speech or task-specific branches. The test covers short English information questions with context. It cannot establish performance for all conversations or for accents as groups.

## Interventions

Use [the randomized driver](../../bench/paired.py) with seed 64102, WebRTC in muted Chromium, PCM microphone transport, high eagerness, both frameworks and one call at a time. Shuffle matched blocks and balance starting order within each worker. Keep the answer profile, voice, permissions, retry bounds, recognizers and machine fixed within the experimental family. The schedule stores the actual implementation, compiled client, model and settings hashes before the first admission. Archive that source when launching. A setup failure has its original place in the schedule. Use the paired driver's resume option only for never-attempted offers after an interruption.

| Arm | Interpretation |
| --- | --- |
| confirmed | Native end followed by permission, then answer generation and voice |
| text | Early private text with native end, voice starts after permission |
| early | Same early text with guarded manual end enabled, voice waits for permission |
| private | Native end with private preparation of the opening audio |
| combined | Early text, guarded manual end and private preparation of the opening audio |
| overlap | Previous v23 cloud policy used as an operational comparison |

Screen all five experimental arms on a development dialogue. The effect of combining the changes is the combined gain over early minus the private gain over text. One dialogue gives no independent confidence interval. A separate interruption challenge exercises acoustic holds, corrections, stale audio and listener acknowledgments on the browser and loopback SIP routes. Test transport and simultaneous calls separately. No public phone numbers.

For the primary human study run **text, combined and overlap**, 144 independent call attempts in 48 matched blocks. For HeySQuAD run text and combined, 96 attempts. The primary contrast is combined minus text. The previous-policy contrast includes recognizer and policy differences. It cannot isolate a single implementation change. Do not use activity from other paid experiments in a scheduled block's ledger window.

## Review and decision

After collection, transcribe the actual return track with an independent Nova-3 pass. Shuffle return clips under opaque IDs. Hide strategy, worker, clocks and generated text from the listener. Retain the reference, caller question, notes, audible track and independent transcript. Evaluate the opening, completion and unsupported or stale speech separately. The listener must hear the recording. The transcription can be wrong. A reference span is evidence, not a literal match rule. Accept accurate paraphrases and a warranted explanation of ambiguity. Keep an uncertain answer as a miss. Reviewers are AI listeners, with no claim of human validation.

For each human source, duplicate all ratings for the five independent units with the smallest SHA-256 of `voice-review-v1|` followed by the waveform digest. A second blinded listener makes these judgments independently. Resolve a disagreement conservatively by requiring both judges to pass the disputed item. Report differences by criterion and sensitivity using first judgments alone. Retain evidence of differences between returned speech and generated text. Never infer audibility from a worker event.

Report successes, wins, losses and ties. The net gain divides wins minus losses by all matched offers. For the primary interval, resample the 24 speaker units with replacement 20,000 times using seed 8316, preserving workers and arms in each draw. Use the 2.5th and 97.5th percentiles. This is an exploratory release check with limited power. Report each worker separately. Do not claim equivalence on a null or negative result.

Recommend a speed change only when the lower paired interval exceeds zero, both workers show no net loss of useful replies, and there are no observed premature, duplicate or stale answers, correction regressions, or increases in fallback delay or audible gaps under matched load. Require no observed loss of opening accuracy, completion or correctness. Compare gross starts, charged or reserved text and audio, costs per offer and per timely success. Require no increase in conservative cost per timely success against the text control. An undefined cost or unmeasured load condition cannot certify a release. Separate per-call reservations from validation and research spending. Do not infer an invoice from local estimates or treat canceled work as free. Leave the previous default in place if evidence is inconclusive.

