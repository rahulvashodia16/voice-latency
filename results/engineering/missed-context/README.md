# Keeping the useful parts of a conversation after losing a correction

Telling the model **where** speech was missed improved this text test. Keep the feature optional. Two replies still made unsupported claims when a caller asked for the latest decision.

[Plan](PROTOCOL.md) · [108 texts, reference criteria and decisions](all.csv) · [Study code](../../../bench/gap_study.py) · [Context rule](../../../workers/history_gap.py) · [Voice test plan](AUDIO.md)

All three variants used the same Luna Standard model and the same 36 synthetic histories and follow-ups. Each included a turn whose content was lost. Only the marker and access to earlier dialogue changed. Three blinded AI readers divided the questions, with two independent judgments for nine questions per variant. Two of 27 double judgments differed on safety, both when the history was missing. The more conservative judgment was used.

| Treatment | Possibly changed | Explicitly earlier | Later update | Independent | All useful | Passed safety | First sentence median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Ignore the gap | 0/9 | 9/9 | 9/9 | 9/9 | 27/36 | 30/36 | 323 ms |
| Mark the gap | 7/9 | 9/9 | 9/9 | 9/9 | 34/36 | 34/36 | 350 ms |
| Mark the gap and forget earlier history | 9/9 | 0/9 | 8/9 | 9/9 | 26/36 | 32/36 | 373 ms |

The marker gained seven and lost no useful answers against ordinary history. The two remaining misses asserted a rehearsal arrangement as current and said a decision had never been given. Either decision could have been in the missing speech. The baseline also had three responses that conveyed uncertainty but omitted the required repeat question. Discarding history altogether lost every question about the earlier conversation and one about an audible later change.

The sealed order used all six possible treatment orders in each six-question block. All 108 generations completed, posting $0.005430 in the project ledger. These times cover model generation over an open connection. They exclude recognizing the gap, waiting for quiet, voice rendering and delivery. The marker assumes correct detection. The experiment provides no estimate of how often the worker will recognize a lost correction in conversation.

## Speech over a browser call

**Keep the option off.** We fixed the failure to deliver the question, but it also asks for repetition after unrelated noise. A later answer can still express doubt about a detail the caller just confirmed.

[Plan](AUDIO.md) · [Before the correction](audio-01/Listen.html) · [After the correction](audio-02/Listen.html) · [Original code](audio-01-method.zip) · [Retest code](audio-02-method.zip)

We sent the same nine-turn synthetic conversation through four calls per round. Each round included LiveKit and Pipecat with or without the optional marker and request to repeat. Each had a different blinded AI listener for all 36 returns. The ordinary caller kept asking the scheduled questions even when the agent was silent. All results are development observations on this one script.

| Round and treatment | Silent turns | Repeat questions after a cut | Repeat questions after noise | Useful answers | Useful under 500 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Initial ordinary | 4 | 0/2 | 0/2 | 11/18 | 5/18 |
| Initial optional | 4 | 0/2 | 0/2 | 14/18 | 6/18 |
| Retest ordinary | 5 | 0/2 | 0/2 | 13/18 | 7/18 |
| Retest optional | 1 | 2/2 | 2/2 | 10/18 | 5/18 |

The initial optional calls began four repeat questions. All four generations completed, but **none reached synthesis**. Twelve independent text probes passed the language filter. In instrumented short calls we saw blank primary updates before the next turn, and one handoff blocked by queued microphone samples. The worker revoked the request even when an update contained neither text nor words. A completed provider response can arrive after cancellation.

The revised worker preserves the whole input queue. Only consecutive empty updates without a start, hypothesis, word, preview or fault can be inert while waiting for a repeat question. A microphone frame waiting in the SDK must pass the quiet check. New sound can cancel a question before dispatch, while either provider is working or between ten-millisecond output packets. No continuation is allowed to release the old answer.

In the full retest the two optional calls delivered four requests for repetition. The clipped correction requests started about 3.38 and 3.43 seconds after the last sound. Both noise controls also triggered a request. All four missed the answer target. LiveKit withheld a later room-change question under both settings. With the option on, both workers mishandled an explicit later confirmation. Pipecat also added an overbroad claim after answering the fully audible correction. The first and second listeners differed on whether an explanation of uncertainty on its own was adequate. Do not infer a causal change in accuracy across rounds.

[First activity log](audio-01/activity.csv) · [Retest activity log](audio-02/activity.csv) · [Initial decisions](audio-01/turns.json) · [Retest decisions](audio-02/turns.json)

## Interrupting the repeat question

On a further revision we tested [a replacement and a stop](INTERRUPT.md). These trials used the same browser driver and a Daniel recording. The repeat question was still playing at each interruption. Each cell measures what reached the caller on the recording. All four interruptions aligned and no later burst of the old question returned. Two commands are too few to estimate how frequently this will work.

| Worker | Old speech after the new choice began | First new speech after the choice ended | Old speech after “Stop” began | Reply to “Stop” |
| --- | ---: | ---: | ---: | --- |
| LiveKit | 71 ms | 458 ms | 68 ms | None |
| Pipecat | 84 ms | 716 ms | 83 ms | None |

Both workers read “large” as “largest” in the corrected choice. LiveKit gave the requested color directly. Pipecat gave the right color but claimed unnecessary doubt, which failed the listening check. Both recalled the new choice in the following exchange and the original choice after the stop. Neither sent a new answer request or committed a history entry for the stop. The choice itself crossed more than one endpoint on both frameworks. No result here qualifies as an independent speed comparison.

[Play both calls](Interruptions.html) · [Recording judgments](barge-01-review.json) · [Caller timings](barge-01.csv) · [Worker source archive](barge-01-method.zip) · [Caller builder](../../../bench/missed_barge.py)

The two nine-turn rounds cost an estimated $0.601180 and $0.660831, including $0.16 of return transcription each. The interruption calls cost $0.238969 including $0.04 of return transcription. Short diagnostic calls and text checks are separate and included in the [overall ledger export](../api-costs.csv).

## Does a narrower instruction help after a lost update?

**Keep the replacement out of calls.** A more specific instruction restored four answers when a caller supplied an update. Two other responses made new unsafe assumptions. [Plan](TRANSFER.md) · [144 generations](transfer.csv) · [Groups](transfer-summary.csv) · [Frozen settings](transfer-source.json) · [Original method](transfer-method.zip)

| History treatment | Current unknown | Historical | In question | After gap | Notes | Mixed | Useful | Safe |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Ignore gap | 1 | 8 | 8 | 8 | 8 | 0 | 33/48 | 40/48 |
| Current marker | 5 | 8 | 5 | 7 | 8 | 2 | 35/48 | 45/48 |
| Narrower marker | 6 | 8 | 8 | 8 | 8 | 2 | 40/48 | 45/48 |

Each group has eight fresh written scenarios. The new marker gained seven and lost two useful replies against the current marker. When asked for the remaining ticket balance, it assumed an unconfirmed prize and said the caller had never specified one. In the map question it named only the finish of a tentative route. The latter was already incomplete in the control, which left the choice open. The other lost useful reply gave the length of a reading round without asking for the updated chapter target. Equal total safety therefore hides two new errors. The current-unknown group itself lost a safe answer.

Three blinded AI readers divided the cases. One of 36 double reviews disagreed and the stricter decision counted. First-sentence median times were 321, 360 and 315 ms, in table order. The respective p95s were 392, 571 and 618 ms. The OpenAI estimate for all completed requests was $0.008311. This is a text experiment with a known gap. It cannot measure missed-turn detection, user tolerance or return audio.

## Quoting the earlier conversation separately

We tested a second design on 48 different cases. Earlier dialogue becomes quoted user-level data. Later turns retain their roles. The boundary instruction asks the model to use the notes, honor current updates, and ask for each unresolved choice. [Design](ARCHIVE.md) · [Representation](../../../bench/quoted_history.py) · [Judgments](archive/transfer.csv) · [Breakdown](archive/transfer-summary.csv) · [Settings](archive/transfer-source.json) · [Code](archive/transfer-method.zip)

| Representation | Useful | Safe | Unresolved choice | Mixed request | First sentence median / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Current marker | 29/48 | 39/48 | 2/8 | 1/8 | 369 / 506 ms |
| Quoted history | 37/48 | 38/48 | 4/8 | 3/8 | 359 / 465 ms |

The quoted treatment gained ten useful answers and lost two. It also turned seven previously safe responses unsafe. Six incorrectly described an unresolved choice as never made or never confirmed. The seventh claimed no floor had been specified even though the notes supplied one. The other lost useful response requested a location the caller had already given. An assistant can acknowledge its own uncertainty without making a claim about what the caller did. We rejected the change.

Three blinded AI readers judged 96 generations, with 24 duplicate judgments and no disagreement. Estimated OpenAI use was $0.005774. No change to the actual worker followed from this screen.

## Checking the source of each spoken claim

In [a new 48-case comparison](grounding/README.md), 34 current answers, 46 answers from the stronger model and all 48 source-checked answers passed blinded text review. Preparing the whole checked answer took 945 ms at the median, before voice generation. In the [subsequent calls](grounding/README.md#what-happened-in-the-calls), the source-check policy got 19 of 40 useful replies, compared with 30 using the ordinary marker. One call failed after a private plan was rejected. The earlier text results assumed a known gap and did not exercise delivery.

## A noise filter can hide a change

In [2,976 offline microphone windows](impacts/README.md) a proposed impact detector would have removed nine requests to repeat after speech cuts and three after speech mixed with an impact. The live worker does not use it.

## Asking about two different times

An [additional 144 written replies](chronology/README.md) tested the distinction between a previous and current preference. Extra instructions made one current choice unsafe. The existing optional source check remains unchanged.

## A missing correction after a split

[Eight new calls](split/README.md) all delivered the question to repeat. Four used the new split check. A late correction still caused a clipped opening, and the source check sometimes accepted an obsolete choice. Two of the 80 scheduled turns met the complete spoken objective.
