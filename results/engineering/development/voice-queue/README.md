# Two ways an answer could disappear

**Both workers now keep the call open after rejecting an invalid private answer. Pipecat also checks for audio already queued when its idle timer expires.** These changes address reliability. They add no pre-recorded words, change no acoustic deadline and do not change any previous score.

[Observed incident](../../missed-context/grounding/README.md#where-the-voices-diverged) · [All 12 timeout cases](collisions.json) · [Pinned SDK and worker digests](hashes.json) · [Implementation and tests at measurement](methods.zip)

## When a private answer fails the check

In a recorded LiveKit call an invalid plan ended the session. No rejected text reached the caller. The earlier worker reported a local rejection as a provider failure. The [adaptive worker](../../../../workers/adaptive.py) now distinguishes the local validation failure of a complete private plan. If no text has been published, it closes memory for that reply, records the failure and ends that response with zero text. The caller can ask a new question on the same connection. Silence on the rejected turn remains a miss. There is no automatic guess or second paid request.

Three local assertions reproduced the fault before the change. The [worker tests](../../../../tests/test_verified.py) exercise a malformed plan, citation from the wrong time, the next checked reply, transport failures and provider errors. Failed or incomplete generation, a missing terminal event, an unexpected model and broken connections stay on the original error path. The test also sends a provider error with the same wording as a local rejection. Matching text cannot suppress an error.

The [SDK test](../../../../tests/generation_probe.py) ran the rejection through the installed LiveKit and Pipecat integrations, then overlapping identical answers with delayed playback, with and without interruption. The obsolete output could not play or enter history. The independently authorized reply passed. These tests use local model events and PCM. They do not establish what a real caller does after a silent turn.

## When a timeout and a packet coincide

In another turn the worker reported one complete ElevenLabs block containing 1,683 ms of speech. Pipecat issued an error 4.46 ms later and returned no audible answer. Release to first prepared audio was 203 ms. Two other deliveries in that call succeeded at 199 and 205 ms. The trace lacked the failing queue's precise state, so we cannot identify this historical cause with certainty.

The installed Pipecat 1.18.0 reader waits 200 ms for an item when using this speaker. When a timeout and the producer run in the same event-loop cycle, the queue may already contain audio by the time the timeout handler wakes up. Meanwhile the producer can finish and clear its busy flag. Ending the context at this point discards the queued frames. Losing only a tail can leave **no SDK error**.

Our [speaker](../../../../workers/pipecat/local.py) uses a local subclass of the pinned context manager. It retries a timed-out read only if the exact same queue is still present and nonempty. The SDK continues to process keepalives, terminators and sample alignment. No delay or extra wait is configured. A replacement context with the same identifier cannot inherit the old read. Task cancellation propagates. The speaker logs a categorical recheck and queue depth. The frame observer records whether future errors were fatal or reported zero audio.

### Forced collisions inside the SDK

The [probe](../../../../tests/frame_probe.py) aligns producer readiness with the real asyncio timeout. It uses the same worker, SDK, synthetic samples, generation handling and in-memory output transport with the stock and revised context managers. The output check compares every byte before packet padding and verifies the padded transport writes independently.

| Input | SDK default, samples forwarded | Revised speaker, samples forwarded |
| --- | ---: | ---: |
| All 43 ms before the timeout | 1,032/1,032 | 1,032/1,032 |
| All 43 ms after the timeout, producer still running | 1,032/1,032 | 1,032/1,032 |
| Whole block on the timeout | 0/1,032 | 1,032/1,032 |
| First 7 ms already sent, final 43 ms on the timeout | 168/1,200 | 1,200/1,200 |
| Interrupted before delivery | 0 sent | 0 sent |
| Empty response | Error, 0 sent | Error, 0 sent |

The samples are 24 kHz mono PCM16. Both collisions had five items pending. Each revised collision required one recheck. A separately authorized follow-up using the identical words and new audio succeeded in all 12 cases. Queue removal, replacement, cancellation, true timeout and keepalive controls passed. No external service, personal audio, physical microphone or speaker was involved.

Run all seven [SDK regressions](../../../../tests/test_voice_sdk.py) from the repository root with the installed worker environments.

~~~sh
MEDIA_TEST=1 .venv/bin/python -m pytest -q tests/test_voice_sdk.py
~~~

These tests reproduce a mechanism on a pinned SDK. They give no estimate of its incidence on real connections. On an SDK upgrade, recheck the private context-manager interface and whether the upstream reader already handles the race.

