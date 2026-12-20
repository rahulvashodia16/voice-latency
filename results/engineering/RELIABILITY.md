# Keeping the next request available

A local trial can show whether old audio leaked, an answer was lost, or a disconnected call kept its slot. It cannot establish production capacity or end-to-end latency on a public phone network. The browser trials used a synchronized software microphone in Chromium. The telephone route used authenticated SIP on this Mac with 8 kHz PCMU.

## Provider failures during a correction

The [controlled failure tests](development/handoff/README.md) cover a blank recognition revision borrowing a later timestamp, an abandoned writer interrupting a healthy request, conflicting provider messages, and a partial audio stream entering history. Only a new caller recording can establish what someone actually heard.

## Withdrawal and recovery

The [playback guard](../../workers/playout.py) tracks the generation of every write. It serializes native submissions, waits for a pending callback through cancellation, and clears the old generation before accepting a replacement. The [queue experiment](cancellation.csv) canceled a long frame in flight. All nine raw trials leaked samples from that frame. None of the nine guarded trials did. All nine guarded replacements arrived. Samples already sent before cancellation remained audible for 70.9–96.5 ms.

Recognizing intent takes longer. In [the short-command experiment](controls/README.md), spoken controls improved timely stops from 1/12 to 9/12 while keeping playback going after all 12 tested listener sounds. The interruption still caused a median break of about 1.16 seconds. On three LiveKit browser examples in `short-ack-browser-02-*` the local hold began 164–187 ms after injected clip start. The hold expired 1,250–1,251 ms later. A negative keyword check alone could resume speech over an actual correction. The [AMI replay](overlap/README.md) and [private preview tests](preview-control/README.md) document those risks. The more aggressive resumption rules remain offline.

A [new request after a stop](recovery.csv) needs a separate correctness and timing check. Fourteen of 16 attempts stopped in time and produced a useful follow-up, and a fifteenth follow-up was also correct. No follow-up met the half-second answer deadline. One first response timed out. [Earlier answer review](recovery-commands.csv) · [Full interruption table](interruptions.csv)

## Telephone delivery

[Three runs of the line experiment](echo.csv) show why packet arrival and on-time playback have separate counters. The first clear run received all 355 expected downstream packets but rejected 204 after their playout deadlines. Three other conditions failed during the first run. The one-minute host load was above 170 in each condition. Later, with load between 8.8 and 13.2 in `wire-03`, the receiver discarded zero late packets on clear and fixed delay, and 13 each on jitter and burst loss. The burst simulation also dropped six upstream packets and four downstream packets. None of those loss figures measures speech quality.

| Last run | Clear | Fixed delay | Jitter | Burst loss |
| --- | ---: | ---: | ---: | ---: |
| Echo time | 218 ms | 292 ms | 282 ms | 296 ms |
| Downstream played | 358 | 357 | 343 | 339 |
| Downstream late | 0 | 0 | 13 | 13 |

The echo path excludes recognition, writing and synthesis. Subtracting this number from a model timing would mix two different clocks. [Telephone driver](../../bench/sip.py) · [Transport analysis](../../bench/transport_report.py)

## Limiting optional work

The [call pool](../../control/pool.py) reserves a slot before starting a worker. Calls share a local room service and a [host admission ledger](../../control/admission.py). Each call owns its notes, audio, history and permits. A provider request that outlives its consumer keeps its permit until a terminal event or a conservative cooldown. The admission limits bound this application. A shared API key can have other active users.

The [fixed-arrival replay](../../bench/pressure.py) uses measured permit lifetimes from two earlier calls. It holds arrivals constant even when an earlier request was denied. For the slow test, each optional request took another 750 ms. The uncertain test marked a subset of optional completions as unconfirmed. Each row below reports rejected confirmed work out of all such requests at **eight simulated workers**. All local permits drained after cooldown. [All 72 conditions](pressure/pressure.csv) · [Input digests](pressure/sources.json)

| Simulation | OpenAI without reserve | OpenAI with reserve | ElevenLabs without reserve | ElevenLabs with reserve | Deepgram either |
| --- | ---: | ---: | ---: | ---: | ---: |
| Slow optional requests | 12/48 | 0/48 | 31/108 | 25/108 | 2/8 |
| Uncertain completions | 40/48 | 4/48 | 29/108 | 21/108 | 2/8 |

For example, protecting confirmed work in the slow simulation turned away 320 of 564 optional OpenAI starts instead of 232. Reserves cannot create more capacity. The [paired browser test](../../bench/concurrent.py) checks actual contention, rejection, page loss and reuse with different notes in each room.

## The microphone queue and the speech handoff

A long event-loop stall can release many reliable microphone packets at once. Two [held-out](heldout/README.md) LiveKit attempts exceeded the 50-frame queue, with peak loop delays of 609 and 2,050 ms. The [adaptive receiver](../../workers/livekit/local.py) now measures accepted but unprocessed samples, including packets waiting inside the SDK. It adds no prefill. Above 500 ms it suspends manual turn ending, confirmation and further speech chunks until the acoustic detector catches up. The [window](../../workers/packet_window.py) aborts on more than four seconds or a discontinuity. Neither a larger queue nor a good transcript refunds time lost to a stall.

The [18-case test](mic-burst.json) used LiveKit's actual 48 to 16 kHz resampler. Two independent resamplings of the same material sometimes differed by one or two integer counts. The [probe](../../bench/mic_burst.py) therefore taps one decoder, checks one 10 ms frame per message and hashes the same bytes before queueing and after reading. The old queue stopped at 80, 250 and 400 simultaneous packets. The new receiver delivered all three in order with exact byte equality. Both stopped at 420 packets and on an invalid sequence. With SDK reads continuing but the recognizer stalled, only the new receiver bounded the backlog at 400 packets. These are deterministic bursts in a local process. Full CPU starvation and a physical microphone can still cause failures.

**Text transformations.** A generated reply can contain Markdown even when the instructions ask for plain speech. In LiveKit the default transformations could then change or divide an already authorized opening. The correct downstream guard refused it. The [cloud adapter](../../workers/livekit/agent.py) now turns those transformations off and retains the identity, phrase order and generation checks. Independent historical results use the original configuration.

The [handoff test](../../bench/handoff.py) ran 10 cases through each of the adaptive and overlap adapters, using the installed SDK and 12 genuine Flash synthesis recordings. The defaults delivered 10/20. Emphasis, bold text, inline code, a symbol and the two-phrase marked case failed on each adapter. The fix delivered 20/20 with all source samples, including the last partial frames. The stale generation released zero samples. All 12 recorded phrases were heard. The identifier spoke the underscore and the numbered instruction spoke its number. The decorative sun produced no extra spoken word. This test covers the interface to synthesis, separate from browser delivery. [Per case](livekit-handoff.json) · [Fixture source](../../bench/marked_speech.py)

## When ElevenLabs accepts a request but sends nothing back

The optional [speech recovery](../../workers/voice_recovery.py) uses one additional [HTTP stream](https://elevenlabs.io/docs/api-reference/text-to-speech/stream) for the identical, authorized opening only after at least 800 ms of inactivity following a completed socket write. A new selection, resumed speech, partial socket activity, budget refusal or lack of optional capacity can prevent it. The original socket keeps its reservation. Only one transport may supply the phrase, including its tail. The option shares the retry allowance with the ordinary recovery path. The 800 ms setting is a development choice and remains off by default.

[Experiment](../../bench/voice_recovery.py) · [Six receipts and recording hashes](voice-stall.csv) · [Race and cancellation tests](../../tests/test_voice_recovery.py)

| Input | Socket delivery to worker | Recovery | First ready audio | Requests | Winner |
| --- | --- | --- | ---: | ---: | --- |
| Opening hours | Normal | On | 1,034 ms | 2 | Socket |
| Opening hours | Held to 2.5 s | Off | 2,512 ms | 1 | Socket |
| Opening hours | Held to 2.5 s | On | 1,026 ms | 2 | HTTP |
| Arithmetic | Held to 2.5 s | On | 1,035 ms | 2 | HTTP |
| Arithmetic | Held to 2.5 s | Off | 2,509 ms | 1 | Socket |
| Arithmetic | Normal | On | 232 ms | 1 | Socket |

An AI listener heard the entire uncut output of each trial. All six delivered a single complete phrase with the correct words. The two injected stalls recovered about 1.48 seconds earlier. One unmodified opening also took over a second, triggering a paid backup which lost to the original. These are genuine provider requests with a controlled read delay at the client. They do not indicate how often a service stalls. The estimate for the six trials including the three extra submissions was $0.04338. None is a caller latency observation.


## Should the room send packets through silence?

The [local transport probe](../../bench/rtc_dtx.py) replayed four already synthesized phrases per call through a LiveKit audio source. The phrases appear in forward and reverse order, and the two settings swap order between blocks. A 10 ms microphone packet triggered each response. The [recorded intervals](transport/dtx.json) include the trip from the browser to that trigger and the complete return. They exclude language model and speech generation. No replies in this test are scored answers.

| Setting | Median idle packets/s | Median onset from trigger | Median response buffer | Concealed samples |
| --- | ---: | ---: | ---: | ---: |
| Default discontinuous transmission | 4.1 | 67.5 ms | 27.2 ms | 0 |
| Continuous transmission | 49.8 | 84.0 ms | 38.8 ms | 0 |

Continuous transmission was slower in all eight pairs, by 5–19 ms with a median paired difference of 17.5 ms. None of the four browser captures had a recorded packet gap or late callback. The largest measured speech-span change was 5 ms with defaults and 11 ms with continuous transmission. Keep the default in the browser path. The numbers do not characterize a physical device, SIP or a remote room server.

## A continuation without words

A caller can resume after an apparent end, yet the next primary endpoint can contain no text. Concatenating the previous transcript before testing the new segment for words could resurrect the obsolete request. The [adaptive worker](../../workers/adaptive.py) now checks the new segment before joining it. Empty or punctuation-only continuations retire the draft, balance the open SDK turn and leave history untouched. Five negative cases originally confirmed the obsolete request. All five now withhold it and accept a clean next request. A substantive correction still joins. [Regression tests](../../tests/test_adaptive.py)

A separate offline test appended a real correction fragment to each of 20 clean test utterances. In 40 combinations with a zero or 100 ms gap, acoustic activity vetoed speech even without a separately detected restart. In seven natural splits on development calls, the last private reading already matched the superseded transcript in three. Later quiet and a matching earlier preview cannot authorize a stale proposal. The replay and both primary-final event orders are available locally in `.local/work/hr-resumed-review`. No new speech recognition ran in these checks.

A [follow-up with two real recognizers](continuation-check/README.md) found two quiet continuations where both repeated the old words accurately, although the recording had changed. The acoustic veto caught both. An isolated burst also triggered it. Withholding a questionable answer can still leave a caller waiting.
## A canceled producer that keeps working

Some providers return a result or a retryable error after a task is canceled. In a controlled regression test, a late failure could consume the replacement’s retry and a stale text task could start speech for a new request with identical words. The [worker](../../workers/adaptive.py) now checks that the task still belongs to the turn and that the exact text or audio buffer is still live. Sharing a genuinely live private opening in the same turn remains possible. [Twenty cases across the five strategies](../../tests/test_stale_producer.py) pass, including the 15 negative cases which failed before the change. These are fault injections with no network traffic.

## Asking for a repeat after abandonment

An experimental option, `--clarify-missed`, applies to assisted and adaptive calls. If the primary still has no new words after an acoustic restart and a three-second wait, the caller has remained quiet for at least one second and there is no pending turn or backlog, the worker may request one short repeat question. The model receives no dialogue or notes for this task. [The filter](../../workers/missed.py) rejects claims, ordinary answers and other out-of-scope text before synthesis. There is no stock replacement. The worker buffers the question privately, checks for speech and tests that the same quiet interval and output channel are still available. Incoming speech revokes playout. Already transmitted samples can remain audible.

The question is excluded from answer history and does not count toward the half-second target. [Cancellation and identity tests](../../tests/test_missed.py) and [local adapter probes](../../tests/missed_adapter_probe.py) cover LiveKit and Pipecat. The option is off by default.

## Missed words and delayed interrupts

The [repeat question experiment](missed-context/README.md) adds an opt-in safety check after voice activity vetoes a provisional answer. If a distinct continuation never arrives, the worker marks the gap in context. When enough quiet follows a single non-command turn, it can ask for a repeat through the protected output. The question is newly generated without call notes or conversation content. The worker validates it, buffers the entire phrase and checks for incoming speech again between output frames. It cannot substitute for the answer. The experiment had false alarms after noise and got some later updates wrong.

Two details mattered for cancellation in the [real interruption test](missed-context/INTERRUPT.md).

* Microphone packets can arrive at the SDK before the worker sees them. Only complete, quiet 10 ms frames can pass the provisional check. The detector uses centered RMS with the minimum speech threshold before learning any new background. Queued words, controls, recognition faults, real backlog and input that has stopped veto the question. Blank primary updates alone do not.
* A blocked SDK capture must remain blocked even if the next generation becomes authorized before Python starts awaiting it. The [writer](../../workers/playout.py) captures the blocked state immediately. Losing the SDK reader retires its outstanding recovery, including when consuming a fault empties the queue. A stop whose onset arrives within the 1.5-second control window remains eligible until that primary turn's final words arrive. A longer request beginning with a stop word is still a normal request.

The [worker tests](../../tests/test_missed.py), [adapter probe](../../tests/missed_adapter_probe.py) and [writer tests](../../tests/test_playout.py) use offline inputs. In the two browser calls, residual speech measured 68–84 ms after a new caller sound. One answer after an interruption expressed unnecessary doubt. A correct stop does not guarantee a correct follow-up.

## A rejected reply and an audio queue race

A [new paired call test](missed-context/grounding/README.md#what-happened-in-the-calls) found a LiveKit disconnect on local answer rejection and a separate silent Pipecat turn after successful synthesis. Both SDKs now handle an invalid private answer without taking down the call. A [forced timeout collision](development/voice-queue/README.md) reproduced both total and partial loss inside Pipecat. The revised speaker recovered every queued sample while preserving the genuine empty response error, interruption and context replacement tests. These results are from local SDK probes.


## Recovery after two endpoints

The [split-recovery study](missed-context/split/README.md) reproduced four split requests and heard four questions to repeat where the previous worker sent none. A new dialogue produced four single-endpoint losses. It also delivered all four requests. The caller waited almost four seconds at the median. This change is confined to optional recovery.

## Browser input integrity

A [check of the virtual microphone](development/microphone/README.md) found discontinuities even in calls passing end alignment. Keeping an all-zero input connected across the simulated questions improved the number of intact clips from six to 16 out of 16 across two local echo comparisons. This concerns the replay setup only.

## Measurement integrity during live playback

The [simulated microphone checks](development/microphone/README.md) found a repeatable startup gap that could pass correlation gates. The revised simulator keeps an all-zero source connected between questions. New trials additionally require a sample-level microphone match. In the [installed SDK checks](development/handoff/README.md#run-the-actual-sdks-against-controlled-faults), a refused native write could leave the end of a sentence playing by itself. The current worker stops later writes for that answer and checks actual submitted audio before saving it in conversation history. A [separate ledger test](development/reservations/README.md) measured the local cost of enforcing each spending cap.

