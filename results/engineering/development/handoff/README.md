# What happens when one part of a reply fails?

**A canceled draft could stop a new answer, and a single audio sample could get a whole sentence entered in history.** We reproduced both failures locally. The changes below prevent those specific failures. They cannot retract words already heard, recognize every incorrect phrase or guarantee a half-second answer.

## Controlled comparison

We ran identical fault injections and positive controls on the implementation before these changes and on the updated build. The tests exercise the real worker methods using fake provider messages, local queues and simulated audio. They use no paid services. Many rows repeat a fault in both assisted and adaptive modes. Their counts measure coverage of deliberately constructed cases. They have no interpretation as rates in live calls.

| What the test checks | Earlier pass | Updated pass |
| --- | ---: | ---: |
| [Primary recognition, restart and failure](../../../../tests/test_primary_handoff.py) | 4/40 | 40/40 |
| [Abandoned stream, receipts and capacity](../../../../tests/test_orphan_deadline.py) | 1/8 | 8/8 |
| [Effect on the selected model reply](../../../../tests/test_silent_stream.py) | 0/2 | 2/2 |
| [Connection close, refusal and stalled writes](../../../../tests/test_stream_retirement.py) | 1/17 | 17/17 |
| [Failed or interrupted text producer](../../../../tests/test_text_terminal.py) | 6/46 | 46/46 |
| [Contradictory streamed and final text](../../../../tests/test_response_integrity.py) | 6/66 | 66/66 |
| [Incomplete speech and cancellation](../../../../tests/test_streamed_frame.py) | 12/40 | 40/40 |
| [Wrong or recycled response identifiers](../../../../tests/test_response_ownership.py) | 1/13 | 13/13 |
| [Repeat prompts and delegated answers](../../../../tests/test_auxiliary_text.py) | 7/21 | 21/21 |
| [Audio accepted by the local output](../../../../tests/test_output_receipt.py) | 15/48 | 48/48 |
| [Withdrawn or malformed preview](../../../../tests/test_preview_revision.py) | 8/35 | 35/35 |
| [Reservation waiting for a connection](../../../../tests/test_preview_admission.py) | 12/37 | 37/37 |
| [Blank update with no word list](../../../../tests/test_nullable_words.py) | 0/4 | 4/4 |
| [Preview overtaken by resumption](../../../../tests/test_preview_order.py) | 2/4 | 4/4 |
| **Total** | **75/381** | **381/381** |

[Case list](proof/faults.csv) · [Source and evidence hashes](proof/index.json) · [Changed files and test sources](proof/changes.zip) · [Earlier replay](proof/earlier.json) · [Updated replay](proof/updated.json)

## Recognition and the right to speak

[Deepgram's Flux interface](https://developers.deepgram.com/reference/speech-to-text/listen-flux?explorer=true) accepts a request to end the current turn. That command carries no particular transcript or turn identifier. We saw the controller take words from a previous message and use the later coverage time of a blank revision. In a synthetic example, the actual words covered only 350 ms and the next sound began at 410 ms. A later blank covering 650 ms made those old words look current.

The [worker](../../../../workers/adaptive.py) now requires words and their microphone coverage to come from the same revision. It checks for acoustic restart before sending and rechecks state after the asynchronous write. A resumption during transmission prevents the completed write from restoring an old decision. The command can still have reached the service. The worker leaves a subsequent revision to its native endpoint.

A terminal [recognition failure](../../../../workers/voice_input.py) takes precedence over queued revisions and a queued final. An immediate callback revokes the draft, ready speech and active playback even when an SDK consumer is waiting elsewhere. A failed secondary recognizer disables that preview only. A deliberate stop during normal teardown remains a cancellation.

### Revise private work before it costs money

A primary resumption can overtake an older private preview in the queue. In both strategies that preview could then appear new and start a paid writer. The [input buffer](../../../../workers/voice_input.py) discards the waiting preview at the resumption, allowing a new one received afterward. A blank primary update clears that primary's earlier timing, confidence and readiness. It preserves an independently supported reading. An explicit null word list on a blank update is safe. Malformed optional updates no longer take down the primary reader.

A withdrawn reading could also be waiting for an OpenAI or ElevenLabs connection. The worker cancels the unsupported private job if it has yet to cross the reservation boundary. It then restores the private quota and pacing clock. It keeps shared audio, independent evidence and an exact matching reading on a resumption. A reservation that already crossed the boundary remains charged until the provider confirms an adjustment. No evidence here measures live frequency or savings. A genuinely late local decode received after a resumption can still refer to earlier sound. The [timing fields](../../../../tests/test_preview_evidence.py) expose the sample and segment positions for later diagnosis.

## Keeping a correction alive

The [controlled replay](../../../../bench/orphan_deadline.py) schedules a private text request at zero and cancels the consumer at 100 ms. A live correction starts on the same connection at 11.75 seconds. An independent caller starts on a different connection at 11.80 seconds. The first request's timer expires at 12 seconds. Four cases have healthy corrections finishing at 12.05 seconds. Before the change the first timer interrupted all four. All four completed with the change. All eight independent callers and all eight subsequent requests completed in both versions.

[Connection handling](../../../../workers/voice_streams.py) keeps the original charge and renews the occupancy lease when another active request still needs the connection. A late terminal can reconcile the original request. When the last consumer leaves, an overdue orphan triggers cleanup and an uncertain end keeps its cooldown. Failure to renew a lease ends the connection. With continuously overlapping traffic a silent request can still occupy a place longer than its original deadline. The replay also injects a second stall, cancellation and a failed lease renewal. It advances a virtual clock. No network latency is measured.

A reader that is closing no longer accepts another request. The socket close handshake is limited to 350 ms, including normal failure and interrupted writes. An unresponsive writer has its own deadline. If a speech refusal arrives partway through the [multi-context sequence](https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-multi-stream-input/), stop sending the remaining text. A successful flush still receives its explicit close request.

A [multiplexed OpenAI connection](https://developers.openai.com/api/docs/guides/websocket-mode) can reuse a stream name. In synthetic traffic, a late completion from an old response could close the new request and settle its reservation. The reader now checks response identity before the receipt callback, even after cancellation. An ambiguous event fails the affected consumer. The reservation remains in place unless a valid receipt from its known owner arrives. An unrelated active request can continue normally. This checks explicit IDs against concurrent requests and the last two rotations of names on that socket. Events that never supply an ID cannot be distinguished this way. No claim is made that the provider has sent these faults.

## Can the reply be entered in history?

[OpenAI streaming events](https://developers.openai.com/api/reference/resources/responses/streaming-events) can finalize a text part separately from the full response. The [consistency check](../../../../workers/response_text.py) compares supplied text against the actual deltas, by item and part when available. It rejects a refusal, a changed digit or sign, mismatched identifiers and text added after a finalized part. It does not replace the words with a guessed correction. The client can still begin delivering a sentence while later words are being written. If the terminal contradicts those words, already played audio can be wrong. A later sentence must not start or enter history on that evidence.

For speech, keep the first 10 ms after onset private until a full frame has arrived, even across multiple provider messages. A one-sample prefix with a final flag is insufficient. This uses the same minimum as the existing complete-phrase path. When an error is known before first playback, suppress the buffered prefix. When playback already started, avoid a second attempt and withhold the incomplete answer from history. A clean frame and a provider terminal are necessary checks here. They cannot establish pronunciation, the presence of every word, or delivery to a physical speaker. The separate [caller-side tests](../../RELIABILITY.md) remain necessary.

The [repeat prompt](../../../../workers/missed.py) and [continuous voice experiment](../../../../bench/duplex_voice.py) also verify the event stream. In the latter, a receipt previously sufficed even when the consumer never saw a terminal event. Completion now requires both. A contradiction can still leave the original request charge in place. It cannot authorize a new voice request or forwarding the disputed words.

### Verify submission before saving history

The [playout check](../../../../workers/playout.py) compares the expected 24 kHz mono PCM after trimming with what the native audio source acknowledged, in order. It stores counts and hashes. The only extra samples allowed are silence at phrase boundaries for a 10 ms marker or padding to a 20 ms chunk. A disconnected, disposed or replaced track, partial write, interruption or changed sample can invalidate history even if the SDK returns the entire text. If the local queue is still draining, wait for it asynchronously for up to one second before saving the answer. This adds no wait before the first sample. Another turn can cancel this final check.

In the [packet test](packeting/packet_variation.py), each of 768 synthetic answers had one to five phrases with different packet sizes and allowed silence. The guard accepted all 768 intact answers. It rejected all 2,304 versions with an altered sample, a missing sample or an added nonzero sample. The [result](packeting/variation.json) covers 101,663 packets. Silence indistinguishable from legal padding can still match. The test cannot detect loss after the native queue. The [microphone check](../microphone/README.md) and the caller's return track address different parts of the call.

Run the current checks at the project root.

~~~sh
.venv/bin/python -B -m pytest -q \
  tests/test_{primary_handoff,orphan_deadline,stream_retirement,streamed_frame,text_terminal,response_integrity,response_ownership,auxiliary_text,output_receipt,preview_revision,preview_admission,nullable_words,preview_order}.py \
  tests/test_silent_stream.py::test_old_deadline_does_not_cost_a_confirmed_answer_or_its_retry
.venv/bin/python -B -m bench.orphan_deadline
.venv/bin/python -IB results/engineering/development/handoff/packeting/packet_variation.py
~~~

The bundle includes the changed worker files, the new text validator, two ledger modules, the replay, the experimental voice backend and test files. Use the matching version in a separate copy of this project. Other worker modules, test helpers and dependencies come from the checkout. The replay uses the Python 3.12 event loop interface.

## Run the actual SDKs against controlled faults

The [installed adapter probes](sdk/measure.py) run each SDK in its own interpreter without network access or account details. They keep framework callbacks, the actual worker and the installed transport. Replace the room and hardware with an in-memory writer. [Earlier results](sdk/earlier.json) · [After the first change](sdk/intermediate.json) · [After the refusal repair](sdk/updated.json) · [Probe versions](sdk/probes.zip)

All four initial tests failed. The old LiveKit path saved an answer in all seven cases, including a skipped packet, a changed sample, a disposed track and a cleared queue. The other three test processes stopped at assertions. They do not establish the outcome of later cases. The first revision passed nine of eleven checks, counting seven existing SDK checks alongside the new four. Two Pipecat cases prompted follow-up work.

* The timer race test waited for 7 ms of audio to leave the worker, which now needs 10 ms. The revised test still sends the 7 ms packet, asserts it stayed private, then supplies 3 ms more. The test now reaches the actual queue timer. Removing the queue recheck still loses the final block. The recheck delivers it and the repeated answer.
* After a refused second 10 ms write, Pipecat continued with fourteen more native submissions. Its padded output contained 7,200 bytes against 6,734 bytes of intended speech. A simple length comparison was misleading. We now assert an exact 480-byte first packet and only two submission attempts. On a negative result, disposed handle or exception, retire all remaining writes for the affected answer. Already accepted speech may still be heard. A late failure cannot reject an independently authorized replacement. The [separate tests](../../../../tests/test_refused_output.py) include refusals before and during a large write, queued continuations, identical-text replacements and a late failure during replacement.

All eleven SDK checks passed after the change. In the terminal recognition checks, both strategies on both adapters retained their four complete replies. All twelve fault cases left no assistant answer in history. The output tests kept all six unaffected, temporarily held or queued replies and no history entry in the ten fault cases. There is no inference here about failure frequency or network delivery. The 381-case bundle above represents the earlier, separate comparison. The SDK probe archive records the additional changes.

~~~sh
MEDIA_TEST=1 .venv/bin/python -B -m pytest -q tests/test_{terminal_sdk,output_sdk,voice_sdk,refused_output}.py
~~~


## Real provider packets

[OpenAI event counts](packets/text.csv) · [ElevenLabs frames and alignments](packets/speech.csv) · [Provider costs and input hashes](packets/summary.json) · [Frozen probe sources](packet-method.zip) · [Collector](../../../../bench/provider_packets.py) · [Verifier](../../../../bench/packet_review.py)

We sent ten neutral text requests through the ordinary OpenAI streaming client. Three used Luna Standard and one used each remaining configured profile. Every reported tier agreed with the requested tier. All ten responses carried indexed fragments and supplied final output that agreed with the stream. For each of the 42 fragments in turn we changed a local copy and retained the original completion events. The worker detected all 42 contradictions. No corrupted stream was sent to a provider. This verifies a specific disagreement check. It cannot protect words a listener heard before the disagreement arrived.

We also sent three phrases to Flash, once with the regular settings and once with synchronized alignment. All six assembled source strings matched. The two normalized strings for the quantity phrase differed from the submitted spelling. On the longest phrase, three of five ordinary audio packets and all five synchronized packets carried source alignment. The final alignment timestamp could exceed the actual length of the recording, even for a single packet. Keep the byte checks and the caller track. Character timing cannot certify what reached the listener. The six results do not isolate a latency effect. Connection order and content differ.

The text meter posted $0.017409. Flash reserved $0.076320. Rechecking the recordings and recorded events produced identical tables. A [separate compatibility check](../../../../bench/scribe_probe.py) sent just the first neutral voice output to the independent transcription endpoint and reserved another $0.01. It returned four timed words. These tests had no caller and count toward no timing score.

