# Private preview as a playback veto

**Keep this candidate offline.** It offers two extra withdrawals in seven staged controls. Across five additional voices it recognizes only 5 of 15 explicit stop, pause or wait prompts. Both modes of the same local decoder also agreed on a false wait during a human suggestion. No study here establishes net benefit in continuous calls.

The candidate can withdraw a single held, already audible reply. It requires an opted-in v2 preview, matching generation and hold, consistent one-word explicit control, at least 310 ms of received quiet, and recent evidence covering the last detected sound. Primary activity, a new onset, a question in the reply, stale input, contradiction or a replacement generation disqualifies it. The candidate cannot release speech, mark a primary turn complete, write user history or use a local word to discard later primary text. The isolated patch tests cover late keyword results, changed reply generation and follow-up corrections. No live integration was made here.

## Results

| Source | Observed result |
| --- | --- |
| Seven short staged controls | Existing keyword detection covered three of five explicit commands. The paced candidate added the other two in both modes. Its own coverage was three of five for retry and four of five for dither. Both denials remained outside the candidate. |
| Seven nasal responses | All seven already triggered reversible pauses in the playback model. The candidate issued zero withdrawals. |
| Five other synthetic voices | Both modes caught one of five stop prompts, zero of five pause prompts and four of five wait prompts. No candidate withdrawal on 225 phrases outside the one-word vocabulary, including 40 questions and 25 continuation prompts. |
| Fifty constructed continuations | No withdrawal on 30 examples with gaps from 80 to 240 ms. Four withdrawals preceded the next phrase on 20 examples with 480 or 640 ms gaps. All four began with an explicit stop. No decision came after the following speech began. |
| AMI headset clips | Each mode withdrew on the same one of 2,363 clips, a suggestion. Neither withdrew on any of 1,003 backchannels or 95 Elicit questions. In each mode, existing playback already paused on 969 of the 1,003 backchannels and extended 932 of those pauses. The candidate added no reversible pauses. |

A fresh keyword check agreed with all 14 stored detections for the staged recordings. AMI and the other sources measure eligibility of the private veto in isolation. Their counts cannot establish incremental withdrawals beyond keyword detection.

The additional staged withdrawals became eligible 310 ms and 357 ms after the marked ends. The old reply was already on hold, so these figures measure when a provisional pause could become permanent. They do not measure end-to-end silence or live caller latency. Both modes performed 38 paced preview reads over 14 original short clips. Preserving the sample stamp of a matching duplicate adds zero decoder reads. In a separate modeled experiment, reading the received PCM again cost about 56 ms per extra short-clip decode on this machine.

Allowing denials in the broader comparison would trigger on 11 backchannels and 5 Elicit questions in retry, and 10 backchannels and 4 Elicit questions in dither. Both modes read a human “yeah” as “no.” A 180 ms pause also let “no” pass before the rest of “no, it’s fine.” The corpus contains genuine standalone lexical denials with ambiguous intent. These counts do not estimate how many real stop requests a service would receive.

## Why the false command matters

The AMI annotation marks the original word as “We” at 1109.90–1110.14 seconds in meeting TS3003a. It begins a Suggest act. The next word “move” starts at 1111.25. Both modes read “Wait.” on evidence ending 236 ms into the isolated clip and repeated it on a snapshot ending 268 ms from file start. They qualified at 540 ms from file start. The second reading contains only 32 ms of additional samples. An earlier word ended exactly where “We” began in the meeting. Replay replaced that surrounding context with the same quiet lead used for every clip, which could allow an overlap to arm where continuous input would have prevented one. This is a lexical false positive under isolated replay. AMI has no annotation of real call interruptions or reliable positive controls for this use case.

## Scope and reproduction

The original 16 kHz samples were replayed with 500 ms of lead and 1,000 ms of tail. No alternate channel or codec. The synthetic subset contains all 260 clips in the development categories for command, negation, acknowledgment, hum, question and continuation. The 50 stress examples join same-voice development words with five silence gaps in memory. The human set retains the complete verified four-shard AMI PCM16 export, including quiet clips. The seven staged voice pairs, five additional synthetic voices, and 12 human speakers are distinct denominators. Rows for the two modes reuse the same audio. Subgroup counts overlap.

`candidate.csv` reports the explicit-only policy, including the already existing pause and extension opportunities under continuous playback and no primary response. `unique_only` ignores duplicate sample updates. `explicit_veto` keeps them. `paced.csv` compares the two paced short passes. Rows labeled denial are hypothetical sensitivity checks only. `sensitivity.csv` includes broader denial-enabled, no-repeat, additional-read and quiet-threshold diagnostics under an assumed hold. `decoder-costs.csv` reports decoder wall time, including shared cached reads in the two-mode benchmark. `provenance.json` records source, model, environment and output digests.

Extract [the offline scripts](offline-methods.zip) into the project root. Use `sh bench/preview_control/reproduce.sh` from the project root with the local development sources present. The paced test uses production preview scheduling and an in-memory evidence instrument. The larger comparison models the queue with measured per-window decode times and a causal microphone clock. One low-priority CPU worker ran the modes serially with a precomputed causal VAD trace and one native thread per ASR invocation. Both omit provider traffic, process transport and hardware playout. The duplicate comparison was added after the first short replay. All 84 comparisons of paced and modeled outcomes agreed across 14 clips, two modes and three quiet settings. Those settings reuse the same clips. These are engineering diagnostics.

Host load varied during the final AMI chunk. The freshness check dropped 30 emissions in 21 clip-mode rows. No ordinary control reached the listener on any of these rows, so no duplicate could confirm one. All remain in the denominator. The jobs still count toward measured wall time.
