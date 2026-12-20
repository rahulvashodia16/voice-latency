# What can the caller hear within half a second?

**A reliable half-second answer is still unproven.** Keep the stable launcher available. The assisted version includes useful reliability fixes and a research path. The two independent speech tests below used a frozen earlier version of that path. None of the later fixes changes those outcomes.

[Listen to the main trial](speaker/Listen.html) · [Listen to the second source](heldout/Listen.html) · [Methods](PROTOCOL.md) · [Eligibility](ELIGIBILITY.md) · [Spend by provider](api-costs.csv)

## Independent human speech

Each source supplied 24 questions. Each question went to LiveKit and Pipecat, with a separate call for each policy. The only user content supplied to each worker was the microphone and an ordinary paragraph of notes. Models had no access to the requested answers, timing marks or grading criteria. The two sources, speakers and host conditions differ. Read the results separately.

| Source and strategy | Useful / attempts | Useful under 500 ms | Median caller gap | p95 |
| --- | ---: | ---: | ---: | ---: |
| [SLUE-SQA-5](speaker/README.md) · prepare text privately | 20/48 | 0/48 | 1,317 ms | 2,009 ms |
| SLUE-SQA-5 · combined | 17/48 | 2/48 | 1,047 ms | 1,622 ms |
| SLUE-SQA-5 · previous overlap strategy | 24/48 | 3/48 | 813 ms | 1,554 ms |
| [HeySQuAD](heldout/README.md) · prepare text privately | 26/48 | 0/48 | 1,642 ms | 4,305 ms |
| HeySQuAD · combined | 37/48 | 2/48 | 1,553 ms | 4,437 ms |

A success needs an audible, useful and correct answer. Measure from the last actual caller sound to new speech on the return recording, including capture and delivery. The permitted gap is at least zero and strictly less than 500 ms across the annotated range. Count every offer, including setup errors, uncertain timing, retries and silence. Report delay percentiles for valid nonnegative starts. Blinded AI reviewers listened to return audio. They had the original questions, notes, grading references and a separate transcription. A second listener checked five source units per study and adverse judgments prevailed. These were human questions with AI review, recorded through Chromium on this Mac.

The combined strategy prepares a limited opening privately and can request an earlier end. The basic text strategy waits for a native endpoint and permission before synthesis. The previous overlap strategy uses different recognition and scheduling. The primary timely difference against the text control was +4.2 percentage points with a paired exploratory 95% interval from 0 to +10.4. That includes zero and the combined strategy lost useful answers on the primary source. The [earlier public comparison](../cloud/README.md) and all repeats on those recordings are development evidence. None qualifies as a substitute for this result.

## What changed in the voice path

| Component | What the evidence supports | Where to inspect it |
| --- | --- | --- |
| Recognition | Send the microphone to regional English Flux immediately. Run the local v2 preview privately. Retry a blank locally. Retain the acoustic check for a possible correction. | [Recognition studies](RECOGNITION.md) · [Quiet corrections](continuation-check/README.md) · [Quantities](quantities/human/line/report.md) |
| Answering | Limit drafts, protect capacity for the confirmed request, and require a direct answer. A plausible alternate hearing can matter. | [Generation studies](GENERATION.md) · [Name ambiguity](hearing/README.md) · [Earlier drafts](development/earlier-answers/README.md) |
| Voice | Require the intended generation and phrase at playout. Spell out values and request number normalization. Check the real spoken output. | [Handoff](RELIABILITY.md#the-microphone-queue-and-the-speech-handoff) · [Pronunciation](pronunciation.csv) · [Delivery](flash-delivery.csv) |
| Recovery | Revoke canceled writes, retire empty continuations, cap microphone backlog and keep old requests from consuming retries. | [Reliability](RELIABILITY.md) · [Interruption controls](controls/README.md) · [Missed history](missed-context/README.md) |
| Budget | Reserve before submission and keep unconfirmed charges. The local meter does not see other users of the accounts. | [Estimation and caps](COSTS.md) · [Current meter](../../control/budget.py) |

The [five-way comparison](dev5/README.md), [joining previews](joined/README.md), [extra last-word check](guarded/README.md) and [native threshold test](end-confidence/README.md) illustrate where an internal gain did not establish a better answer at the caller. None of those comparisons can justify relaxing the release rule.

## What the research changed

[Full research assessment](../../../voice-latency-research/research/notes/final_report_voice-turn-latency-1dc3b3.md) · [Last30Days research](../../../voice-latency-research/research/notes/last30days-voice-latency.md)

The developer accounts found in the four deep searches gave us failure cases to reproduce. The research review checked those ideas against framework behavior, provider guidance and measurement studies. We used the ideas to design tests. All performance figures here come from project measurements.

* **A transcript can hide a delivery failure.** We kept both tracks on the caller clock, checked them against independent transcripts and listened for missing units, stale words, false starts and interruptions. In the [recovery tests](missed-context/README.md), complete generations sometimes produced [no audible question](missed-context/audio-01/Listen.html).
* **A pause can be part of a correction.** We kept the microphone live, tested a reversible hold and checked whether the next spoken answer and later recall honored the correction. See [the acoustic probe](continuation-check/README.md) and [the listener-feedback tests](overlap/README.md).
* **Preparing an answer competes with handling a correction.** We separated private text, private speech and endpoint timing, restricted what can play, tested delayed and canceled requests and charged discarded work. See [the paired calls](dev5/README.md), [capacity checks](RELIABILITY.md#limiting-optional-work) and [cost estimates](COSTS.md).
* **Software playback is only one part of a call.** We tested browser delivery, authenticated SIP on this Mac, dropped packets, scheduling stalls and delayed writes separately. No public phone number was called. [Telephone tests](RELIABILITY.md#telephone-delivery) · [Queue and cancellation checks](RELIABILITY.md)

## Scope

The earlier score of [29 useful starts in 102 offers](../cloud/README.md) describes the previous work. Those recordings and any repeats on the same speech now count as development. New trials run on this Mac. Chrome measures software audio return. The phone route is local authenticated SIP with PCMU. No physical headset, public telephone network or production deployment has been validated.

## Earlier engineering observations

* A synthetic WebRTC stress test submitted one 520 ms frame to a 40 ms source, cleared it after 30, 50 or 70 ms, then submitted a replacement. The control leaked the canceled tone in three of three runs. The protected path leaked that tone in zero of three and delivered the replacement each time. Earlier sound still arrived after the clear for 71.8 to 92.5 ms. This isolates a queue race. Caller intent recognition is a separate source of delay. Local evidence lives in `runs/race-paired-1`, generated with `bench.native_race`.
* Replaying the archived 102 sets of recognition events with `bench.turn_replay` plans 321 to 336 answer requests versus 1,065 logged requests. It matches 99 prompts early versus 101 for the original. The range covers unobserved split requests. It estimates opportunities only. No audio or success score is assigned by replay.
* In the first conversation interruption trial the worker requested an acoustic hold within 82 ms. Old speech on the return continued for about 1.05 s in LiveKit and 0.89 s in Pipecat. Both spoke the corrected arithmetic answer and retained the updated destination. The second run lost local preview under load and had zero starts passing the acoustic timing rule on 16 turns. See `runs/assisted-interrupt1` and `runs/assisted-interrupt2`, with independent Nova-3 audits of the received tracks.
* In the OpenAI delay experiment, 25 of 31 development requests launched a second generation after 260 ms. No backup won. The new strategies use a single primary. See `runs/screen/delayed-1.jsonl`.
* On the loaded host, the first timestamp-based test in `runs/wire-01` received all 355 PCMU packets in sequence and rejected 204 after their playback deadlines. Three other profiles failed. This is a local timing stress case.

