# A complete sentence in the log can stop mid-word

In [the first dialogue](../../spoken-output/phonon-1-1/Listen.html), Pipecat released a full answer about missing sticks. The caller heard it through only part of the word after “twelve more”. The synthesis request went out about 423 ms after the nominal question end, the first playable block arrived around 618 ms and release came at 1,097 ms. Its completion receipt came at 6,671 ms, after the next caller turn began. The audible start was 1,093 ms on the separately aligned caller clock. The response failed.

[Per-attempt records](per-offer.csv) · [Counts](summary.csv) · [Original file digests](sources.json) · [Method](../../../../bench/tail_exposure.py)

## Would waiting for a complete phrase help?

The historical log tracks completion of the provider permit. A clean receipt can include a provider error. The delay could be in audio, a terminal message, a consumer or scheduling. The recording proves a cutoff. It cannot locate the delay in the provider.

For the [previous 208 speech offers](../voice-wait/README.md) and the 40 new Flash offers, match the first released phrase to one exact submission under its own permit. Require one known dispatch, first playable block and settled permit. Measure the positive part of the time from the later of release and playable audio to terminal receipt. Use zero when the work is already complete. This measures the additional wait that was visible on that schedule. Changing the streaming policy can change both scheduling and interruptions.

| Worker | Offers | Matched | Additional wait above zero | Median | p95 | Longest | Timely starts exposed to crossing 500 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| LiveKit | 124 | 119 | 79 | 21 ms | 194 ms | 817 ms | 2/15 |
| Pipecat | 124 | 121 | 78 | 27 ms | 297 ms | 5,574 ms | 5/14 |
| Both | 248 | 240 | 157 | 24 ms | 254 ms | 5,574 ms | 7/29 |

Eight offers lacked a release. Only one completion arrived over a second late and only that one crossed the next caller start. Adding the visible wait to each caller gap under fixed timing would put seven observed successes at or above half a second. This calculation changes no measured answer. Buffering cannot prevent a real interruption after playback begins. Test transfer faults and stale replies separately before considering a change.

## Protecting each phrase against a mid-stream failure

The optional `--complete-voice` switch is available on cloud assisted and adaptive calls. The worker keeps the PCM for each answer phrase private until the selected stream finishes cleanly. It checks the generation, buffer identity and caller activity again at handoff, preserves the onset, and rejects malformation or more than 45 seconds of PCM. A partial fault does not spend a second request. The [ElevenLabs multi-context protocol](https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-multi-stream-input/) marks completion separately from intermediate chunks. Only an explicit Boolean true can complete a context. A null flag on a PCM packet leaves it open. It records aggregate block sizes, inter-arrival gaps and time after the last PCM separately from the terminal event.

The protection is per phrase. A clean terminal cannot verify the words, prevent a later network outage or make an entire multi-sentence answer atomic. The separate missed-turn prompt has its own delivery policy. Normal streaming stays available and remains the default.

### Tests without new provider requests

[Fault driver](../../../../bench/phrase_fault.py) · [Sources and schedule](fault-01/sources.json) · [156 sample comparisons](fault-01/samples.csv) · [12 RTC comparisons](fault-01/rtc.csv) · [Unit tests](../../../../tests/test_phrase_delivery.py)

We broke each of 52 previously collected Flash recordings into packets. In all 52 clean cases the outgoing bytes matched the original speech after the standard leading-silence trim. With transport loss halfway through, all 52 emitted zero bytes. Another 52 injected a single unmatched byte and all emitted zero bytes. No retry occurred. This tests the actual worker pipeline using prerecorded inputs only as transport fixtures.

A second experiment used two distinct tones for the start and end of a phrase on a decoded local LiveKit track. Initial and replacement tones arrived in all twelve calls. The following table counts detections of at least four 10 ms frames at the relevant frequency. All expected absences also had zero detected frames.

| Injection | Streaming prefix / end | Buffered prefix / end |
| --- | ---: | ---: |
| Clean finish | 2 / 2 | 2 / 2 |
| Connection dropped | 2 / 0 | 0 / 0 |
| Interrupted before completion | 2 / 0 | 0 / 0 |

On the two clean attempts per mode, decoded prefix detection moved from 92 to 202 ms for the 100 ms wait and from 75 to 399 ms for the 310 ms wait. The delays are injected. They do not estimate production latency. These controls bypass recognition, text generation and conversation timing and cannot count as answers. The interruption explicitly revoked output before completion. Normal streaming had already begun when interrupted, which can be the correct behavior on a call.

## A live packet exposed a missing compatibility case

A [second fault pass](fault-02/rtc.csv) and [all 156 byte checks](fault-02/samples.csv) passed after stricter transport validation. A real Flash submission then failed. A diagnostic repeat captured only field types and the completion value. In the packet carrying sound, `audio` was a string, `contextId` was a string and `isFinal` was null. In the next packet the audio was null and the flag was true. The first validator rejected the intermediate null.

The corrected receiver accepts null as an incomplete packet. It rejects integers, strings and conflicting completion signals. The new [regression tests](../../../../tests/test_phrase_delivery.py) reproduced the original failure in both delivery policies before the fix. A third live submission returned 85,272 bytes of mono 24 kHz PCM in one block. Listening confirmed the whole sentence, “The next train leaves at noon.” The three preflight submissions together reserved $0.017280 on ElevenLabs. These checks include no caller timing.

[All 156 byte checks](fault-03/samples.csv) and [12 local RTC checks](fault-03/rtc.csv) passed on the corrected code. For the two clean terminal delays of 100 and 310 ms, first detection in streaming mode took 93 and 82 ms, and buffered mode took 179 and 373 ms. A retained phrase needs at least 240 samples from onset. A single final sample cannot qualify. A failed socket write after provider audio has already reached that request cannot trigger a new synthesis. Authority is checked again when a waiting request acquires the send lock. Background cleanup of a losing standby stream is tracked through channel shutdown.

[Second build](fault-02/methods.zip) · [Corrected build](fault-03/methods.zip) · [Inputs](fault-03/sources.json)
