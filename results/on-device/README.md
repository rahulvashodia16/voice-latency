# How often can a caller hear a useful reply within 500 ms?

[Walkthrough](../Walkthrough.mp4) · [Slides](../On-device.pdf) · [Browser calls](../Browser-Calls.mp4) · [AI-to-AI phone calls](../Local-Calls.mp4) · [Offline audio](../Listen.html) · [Methods](Methods.md) · [Design research](Design.md)

**The answer depends on the question.** In the two development calls about travel, both agents started every reply in time using the original 2B model and balanced pauses. In four answers they tied currency advice to an unrelated workshop fee. The caller deliberately interrupted two more. That left ten useful replies that started within half a second.

We start the clock at the caller’s last speech sound and stop it at the first new agent speech in the returned audio. An early interruption fails, as does a gap of exactly 500 ms. Every attempt stays in the denominator. The second score also requires a complete, useful answer and one final transcript. The answer can take longer to finish. The content review is an AI assessment, with individual reasons available for inspection.

## Direct instructions on a second set of voices

In 96 new calls on an M5 Mac, the grammatical end detector delivered **27 useful replies within 500 ms out of 48**, up from 14 with balanced pauses. Accuracy across all 48 attempts fell from 36 to 33. Keep the detector experimental. The [plan and source selection](../../bench/callers/requests-plan.md) used 12 instructions and 12 questions whose source text lacked a final question mark. Each recording went to both workers in a fresh session under each policy with identical conversation weights and no notes.

| Caller speech | Balanced useful | Direct useful | Balanced useful under 500 ms | Direct useful under 500 ms |
| --- | ---: | ---: | ---: | ---: |
| Instructions | 19/24 | 16/24 | 1/24 | 12/24 |
| Questions | 17/24 | 17/24 | 13/24 | 15/24 |
| Both | 36/48 | 33/48 | 14/48 | 27/48 |

On matched offers, 14 changed from a miss to a timely useful answer, one changed in the reverse direction and 33 were unchanged. LiveKit improved from 7 to 13 and Pipecat from 7 to 14, each out of 24. These outcomes share recordings across frameworks. The [per-group counts](../engineering/requests.csv) include two premature starts, one uncertain alignment and one split under each policy. Of 40 apparent direct starts under 500 ms, only 39 had verified timing. Playback on [LiveKit attempt 15](requests-direct/livekit-15.flac) contained no reply. The recognizer had signaled a new start 21 ms after commitment. That failure remains in the denominator. Three AI listeners reviewed the returned sound in shuffled batches. See their [balanced judgments](requests-review.csv) and [direct judgments](direct-review.csv).

The [grammar screen](../engineering/grammar.csv) recognized 16 of 18 commands. It missed requests beginning with “Correct” and “Please lower”. No statement or fragment in that 22-item check triggered the fast path. A separate [grounding experiment](../../bench/grounding/README.md) compared eight combinations of models and instructions over 320 answers. Its phrase-generation times exclude recognition, transport and speech synthesis.

## How the agent works

The identical microphone interface accepts the caller’s audio on each framework. Parakeet transcribes it on the CPU. Qwen 3.5 writes a new answer on the Mac, and Phonon speaks the words as they arrive. If the caller sounds nearly done, the agent can work on a private draft and start preparing its voice. Speech waits for confirmation. If the words change, the draft can be discarded.

LiveKit uses its preemptive generation and synthesis. Pipecat uses eager recognition with a gate that delays publishing a draft. The Pipecat worker prepares the first phrase privately and checks it against the confirmed text. Both frameworks use a local LiveKit room for transport. The comparison includes the integration choices, model and room. Small differences between two calls cannot establish which SDK is faster in general.

No pre-recorded opener, table of answers or question-specific branch is part of the on-device agent. A test driver owns the caller files and reference answers. Each agent receives microphone audio, any optional background supplied through the call form, and its own conversation history. The older [cloud study](../../REPORT.md) includes a separate office-hours experiment.

## Comparable browser recordings

The same eight caller clips were played once per framework in each row. The caller asks about a trip and a workshop, changes destination, interrupts an explanation and tests recall. Each framework starts with fresh history. These are development examples. The public recordings below give a broader test.

| Voice pipeline | LiveKit median | Pipecat median | Started in time | Useful in time |
| --- | ---: | ---: | ---: | ---: |
| Earlier cloud demo | 1,572 ms | 1,284 ms | 0/16 | 0/16 |
| 2B, fixed medium | 471 ms | 428 ms | 12/16 | 7/16 |
| 2B, adaptive fast | 360 ms | 364 ms | 13/16 | 8/16 |
| 2B, adaptive balanced | 400.2 ms | 404.5 ms | 16/16 | 10/16 |
| 2B, balanced with conversation training | 418.5 ms | 399.5 ms | 15/16 | 13/16 |
| 4B, adaptive balanced | 499.8 ms | 558.5 ms | 5/16 | 2/16 |

**Listen to [LiveKit](browser-balanced/livekit.flac) and [Pipecat](browser-balanced/pipecat.flac).** In the original balanced pair, even shifting the estimated caller endpoint by 30 ms in either direction leaves 16/16 starts in time. On the repair café task the same settings produced 14/20 starts and 12/20 useful replies in time. One time measurement was uncertain. The 4B model produced more acceptable answers on that task, 17 versus 16 when ignoring the deadline, but only three were useful in time.

## Public recordings of ordinary questions

We gave each framework the same 31 public English recordings. Each clip started a new WebRTC call with empty notes and history. The model received audio only. The source includes pauses, different voices and background sounds. We kept every attempt, including a repeated question recorded twice. The first two rows use fixed medium pauses. The replays use balanced pauses and the live spoken delivery instructions. See the [first reviews](review.csv), [original model replay](replay-review.csv) and [trained model replay](tuned-review.csv).

| Configuration | Median | 95th percentile | Starts under 500 ms | With 30 ms to spare | Useful in time |
| --- | ---: | ---: | ---: | ---: | ---: |
| LiveKit, first run | 492.7 ms | 688.2 ms | 15/31 | 11/31 | 4/31 |
| Pipecat, first run | 456.3 ms | 680.4 ms | 19/31 | 17/31 | 4/31 |
| LiveKit, balanced | 415.2 ms | 473.7 ms | 28/31 | 27/31 | 8/31 |
| Pipecat, balanced | 419.7 ms | 559.8 ms | 25/31 | 23/31 | 6/31 |
| LiveKit, balanced with training | 423.7 ms | 473.2 ms | 29/31 | 28/31 | **15/31** |
| Pipecat, balanced with training | 435.3 ms | 556.5 ms | 27/31 | 22/31 | **14/31** |

**The strongest of these runs** was the model trained on conversations. It started 56/62 replies within 500 ms. The median was 432.5 ms and the 95th percentile was 531.3 ms. Both agents talked over the same hesitation. Four more replies were late. Of the 56 starts in time, **29 passed the content review**. On a question about directions, [the original model](replay-balanced/livekit-25.flac) provided an invented bus route, while [the fine-tuned model](replay-context/livekit-25.flac) asked where the caller was starting. On a question about Pluto, [the fine-tuned model](replay-context/pipecat-30.flac) confidently gave the wrong number of moons. These are repeated examples. Two frameworks processing the same question count as two attempts and one unique recording.

**What got faster.** The original balanced model produced 53 starts in time over 62 attempts, up from 34. One replay timing was uncertain, three starts were early and five were late. The [Pipecat origami clip](replay-balanced/pipecat-23.flac) illustrates how a caller’s pause can split a single question. The replay also changed the prompt and ran at a different time, so it measures a complete configuration. The fresh start on each clip means it does not test longer conversation memory.

**The cost of starting early.** The first run made 115 local model requests for 62 attempts. The balanced replay made 242. It discarded work when callers continued. On turns with one final transcript, the last draft preceded confirmation by a median 209 ms in LiveKit and 196 ms in Pipecat. That time can cover part of the generation and voice work. The [stage breakdown](stages.csv) reports the number of usable observations for each measurement. Model requests here were local. Sending the same speculative workload to a paid API could increase costs.

## What fine-tuning changed

We trained twice, first on single questions and then on conversations with topic changes and corrections. The [first adapter](../../bench/adapter/README.md) gave 13 useful replies in time in 20 repair café turns. A simple delivery instruction with the original weights gave 16 on that test. These were fixed medium calls.

With balanced pauses and the same delivery instructions, the [conversation adapter](../../bench/adapter/transfer.md) improved the combined travel and repair café result from **22 to 28 useful replies in time out of 36**. It also had one early interruption, compared with none on the original. An unusual [browser timing discrepancy](Methods.md#which-clock-counts) coincided with the interruption. We kept the failure and followed the [selection rule](selection.json). Original 2B is the default. Fine-tuned 2B is available in the local demo.

A separate [parcel conversation](parcel-context/livekit.flac) used another voice and a new business. Both versions started 20/20 replies in time and scored 14/20 useful. The original invented daily opening hours. The trained model recognized that it lacked the hours but assumed that the caller could pay to ship an overweight parcel. The three facts in the [call notes](../../bench/callers/parcel/input.json) did not support either claim.

## Telephony and eagerness

These calls use authenticated SIP and real 20 ms RTP packets at 8 kHz on this Mac. A local bridge joins the same voice agents to the room. They include telephone coding, buffering and return playback. They do not measure a carrier, public phone line, handset or travel across the internet.

| Original 2B settings | LiveKit median | Pipecat median | Split questions | Started in time | Useful in time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Low, 640 ms | 986.5 ms | 934.1 ms | 0 | 0/16 | 0/16 |
| Medium, 248 ms | 618.6 ms | 578.8 ms | 0 | 0/16 | 0/16 |
| High, 176 ms | 558.5 ms | 544.1 ms | 8 | 3/16 | 0/16 |
| Adaptive fast | 459.3 ms | 464.1 ms | 2 | 12/16 | 4/16 |
| Adaptive balanced | 482.9 ms | 473.7 ms | 0 | 13/16 | 7/16 |

The fixed settings vary how much silence confirms the end of speech. Moving from low to high shortened the wait but split eight questions. With adaptive settings, the agent can draft as the voice trails off. A predicted question allows a shorter pause than a statement. The change from medium to balanced tests the whole policy, including the earlier draft.

**The SIP result is close to the boundary.** Only three of the 16 balanced starts remain in time with a 30 ms margin on both sides. Pipecat’s first turn took exactly 500 ms and failed. Both agents misheard Rome as Roan in this pair. Hear [LiveKit](phone-balanced/livekit.flac) and [Pipecat](phone-balanced/pipecat.flac) change the currency on turn five. The telephone route can affect the words as well as the time.

**A smaller buffer helped timing.** A separate [echo experiment](Methods.md#separating-telephone-delay-from-model-delay) with no AI took a median 223.5 ms round trip. Reducing the mixer’s buffer took that to 198.1 ms. With full calls through the experimental bridge, the two median gaps fell to [463.3 ms on LiveKit](phone-shorter/livekit.flac) and [458.7 ms on Pipecat](phone-shorter/pipecat.flac). Both missed the first question and started the next seven replies in time. Nine starts had 30 ms to spare. The answer quality varied between runs and only 6/16 were useful in time. The bridge is a separate experiment. The regular phone demonstration uses the standard buffer.

The [conversation fine-tune over standard SIP](phone-context/pipecat.flac) had median gaps of 510.3 ms on LiveKit and 485.6 ms on Pipecat. Only 9/16 replies started in time. Eight were useful in time. Changing the weights had different effects on the browser and phone samples.

## An AI caller that listens

A separate local model was given the goal of planning a Sunday planetarium visit with a six-year-old niece. It generated each question and received only telephone audio for the follow-ups. Temperature zero and similar responses led to nearly identical conversations. The agent had a description of the show. There were no sample answers or booking tools.

**The original calls failed on facts.** The caller suggested an afternoon show. Both agents accepted that assumption and gave 2:30 p.m. instead of the supplied 10:30 a.m. Both quoted the adult fare of £8 for the pair instead of adding the £3 child fare. Both gave unsupported ticket advice. The caller repeated those mistakes. On [LiveKit](guests/livekit.flac) the three gaps were 677, 679 and 608 ms. On [Pipecat](guests/pipecat.flac) they were 531, 561 and 404 ms. Only one start was in time. None of the six full replies was reliable. The [follow-up experiment](../../bench/grounding/README.md) uses different conversations to check whether the model can correct a mistaken premise.

## Pausing and correcting the agent

We played three sentences with internal pauses of 380 to 520 ms to each agent. On fixed medium both agents started too early on all three. Balanced pauses cut this to two early starts in six attempts. Low waited through every pause and took a median 823 ms. No setting produced a useful answer in time on these six difficult turns. The [Pipecat recording](pause-medium/pipecat.flac) shows why the transcript alone is insufficient. On the last turn the agent starts speaking during a correction, stops, and eventually answers green. In [Listen.html](../Listen.html) select **Recordings**, **Hesitations · medium**, then **Agent only**.

A separate Pipecat pilot once played two replies to a single question. A cancellation could pass an earlier queued draft. We fixed the ordering and retained [the failed call and the matching retest](Methods.md#why-one-reply-played-twice). This pilot is outside the paired results.

## Check the evidence

- [All turn measurements](turns.csv) and [summary by condition](summary.csv) include early, uncertain and missing responses. Percentiles use signed measured gaps. A negative number means the agent spoke before the caller finished.
- [Conversation comparisons](comparison.csv) include all attempts, word counts and model requests. [Review notes](assessments.csv) link to the exact recordings by hash. Several draft requests can occur during one question.
- [Paired outcomes](paired.csv) show which settings gained or lost a pass on the same question and framework. [Stage timings](stages.csv) keep the sample sizes visible for overlapping work.
- [Source recordings and credits](../../bench/callers/README.md) include the public audio selection. The [audit procedure](Methods.md) reconstructs timing from lossless stereo samples, with the caller on the left and agent on the right.
- [Run a new call](../../README.md#try-a-real-agent) in English with headphones and any facts you want to supply. Setup time precedes these measurements. The measured browser calls inject audio into a muted Chromium session. Room noise, acoustic echo, actual microphone hardware and loudspeakers were outside the experiment.
