# How much time is left to answer?

Only a useful answer audible at the caller can meet the goal. The stage tests below diagnose delay and error. They cannot be added together to predict a hit rate. Recognition, writing and speech preparation overlap, and the network changes between runs.

## Begin work sooner without committing

[The planner](../../workers/turn_policy.py) starts bounded private text requests from speech updates. It keeps space for corrections. The assistant can prepare one possible opening privately. A different last word can invalidate that opening. Only the selected request can authorize a release. If a draft produces the same string as a later answer, the framework still has to present the right generation ID and the next authorized phrase. History commits require the matching completed, uninterrupted answer. [Adaptive worker](../../workers/adaptive.py) · [LiveKit](../../workers/livekit/agent.py) · [Pipecat](../../workers/pipecat/agent.py)

The [development replay](development/pacing/README.md) spaced short speculative revisions while a newer primary reading was arriving. It also restored the timing and budget of a request refused before submission. For 181 eligible final requests out of 200 earlier offers, this moved the estimated number of matching requests started before speech ended from 90 to 99, while estimated starts fell from 905 to 837. This result assumes no lane pressure and a nominal speech clock. The [replay table](development/pacing/scenarios.csv) also checks occupied lanes and lower budgets. It uses its own frozen [index](development/pacing/index.json).

We also tried [predicting one missing word locally](development/word-lead/README.md). A simulation with four concurrent places and 550 ms per request advanced eight writers and delayed two by at least 75 ms. It required 47 more answer starts for two more requests to start before the caller finished. No guesses were sent to a live provider.

## OpenAI text generation

In a [separate delayed-backup test](../../bench/hedge.py), 25 of 31 requests launched a second generation after 260 ms. None of those backups produced a complete opening first. [Per-request timing](delayed-backup.csv) The live candidate uses one primary. Answers must start with substance, respect the last correction and cover every part. Unsupported permissions, unsupported tool actions and incomplete corrections fail.

| Paired text checks | Good opening and complete | First sentence median | First sentence p95 |
| --- | ---: | ---: | ---: |
| Luna Standard, earlier | 32/36 | 384 ms | — |
| Sol Fast, earlier | 34/36 | 528 ms | — |
| Luna Standard, later | 31/36 | 517 ms | 1,042 ms |
| Luna Fast, later | 32/36 | 503 ms | 2,532 ms |

[Earlier comparison](reply-models-01.csv) · [Later comparison](luna-tier-now.csv) · [Sender](../../bench/reply_models.py) · [Response policy](../../workers/answer.py). The comparison uses text and repeated development prompts. Responses can vary even with the same prompt. The slight later median advantage and one more complete answer do not justify switching to Fast given the observed tail. Luna Standard remains the default. [Earlier prompt comparison](reply-check.csv) · [Revision check](reply-policy-02.csv)

A missing first token caused nine-second failures on both frameworks. The experimental path checks the connection 1.25 seconds after selection. It can retire the socket only for a permitted, still-current response with no first token, a single live owner, at least a second without traffic and enough capacity. It allows one bounded replacement inside the existing deadline, keeps the prior reservation and checks for resumed speech again before dispatch. A partial answer or a second active consumer prevents retirement. [Loopback and failure tests](../../tests/test_silent_stream.py) · [Connection handling](../../workers/voice_streams.py)

A test server accepted an entire request and withheld every reply. The client closed that connection, opened another, sent the same input and produced just the replacement answer. A separate injected socket never acknowledged close. A 350 ms bound allowed cleanup. These are controlled fault tests. The [live repeat](development/summary.csv) completed both ten-turn calls without needing a retry. **Zero of 20 starts** met the timing target, with a 972 ms median and 1,405 ms p95. The blinded review accepted 17 replies. The worker loop peaks reached 317 ms and 180 ms. [Runtime measurements](development/runtime.csv) · [Stage medians](development/path-summary.csv)

The [stream integrity check](development/handoff/README.md#can-the-reply-be-entered-in-history) compares available final text against the exact deltas, including signs and digits. The check also covers intent, repeat prompts and delegated replies. A matching receipt certifies neither meaning nor audibility.

## ElevenLabs speech

[Pronunciation check](pronunciation.csv). In eight isolated sentences with written values, one kept its intended value with the old default. All eight did with forced text normalization. All eight also did when the text already spelled out the value. The assisted voice asks for spoken forms and forces normalization on its connection. The test includes leading zeros, decimals, a minus sign, a time, a date, currency and a percentage. It cannot guarantee correct speech for other inputs.

[ElevenLabs documents automatic buffering](https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-multi-stream-input/) for the multi-context socket. We compared it with the same short complete sentences, forced normalization, voice, flush and close. Two fresh connections per block served 12 paired sentences. The second block reversed which mode went first for each sentence. We timed the first block with a sample passing the same energy threshold the adaptive worker uses. All 48 synthesis recordings were heard in waveform hash order with the settings hidden. All preserved the words and values without repetition. [Code](../../bench/flash_mode.py) · [Results and audio hashes](flash-mode.csv)

| Mode | First block of 12, median | Second block of 12, median | All 24, median | All 24, p95 |
| --- | ---: | ---: | ---: | ---: |
| Explicit flush | 230 ms | 300 ms | 253 ms | 558 ms |
| Automatic | 236 ms | 204 ms | 217 ms | 475 ms |

Automatic mode won 11/24 pairs. Its median paired difference was 2.9 ms slower even though its overall median was lower. The difference between medians and the median of within-pair differences are distinct summaries. Two connection pairs and repeated phrases give weak evidence. Keep explicit flush for the matched test. This screen reserved 2,128 character units ($0.38304). It did not transmit caller audio.

## Check the return path

In [nine protected and nine raw queue tests](cancellation.csv), the raw path passed canceled audio in every test. The [guard](../../workers/playout.py) passed it in none, while all nine replacements arrived. Earlier material still drained for 70.9–96.5 ms after the clear. A device or network can contain audio the application can no longer retract. [Reproduction](../../bench/native_race.py)

The [playback controls](controls/README.md) and [mid-speech corrections](interruptions.csv) cover what happens when the caller speaks again. A delay while identifying intent is a separate problem from a frame that escapes after cancellation.
## Two ways to deliver the same complete sentence

The [streaming HTTP endpoint](https://elevenlabs.io/docs/api-reference/text-to-speech/stream) accepts complete text up front. We tested it against the worker's multi-context WebSocket using identical words, model, voice, 24 kHz PCM and forced text normalization. The [test](../../bench/flash_delivery.py) sent 12 pairs per block over two fresh connection pairs. Each sentence went first on each route once. All measured requests reused a connection. Four separate warm-ups are included in the [full table](flash-delivery.csv) and $0.40608 reservation. One AI listener heard the 52 clips in waveform hash order with transport labels hidden. All preserved the intended words.

| Measurement on 24 warmed requests | HTTP stream | Multi-context socket |
| --- | ---: | ---: |
| First audible block, median | 211 ms | 234 ms |
| First audible block, p95 | 481 ms | 504 ms |
| Last block, median | 331 ms | 367 ms |
| Last block, p95 | 555 ms | 539 ms |

HTTP produced the first audible block sooner in 18 of 24 pairs, by a median paired difference of 26.6 ms. The four cold onsets took 516 to 592 ms each. A new connection can erase the warm advantage. One active sentence does not reproduce competing drafts, cancellation, server-side occupancy, or pauses between questions. This check uses the decoder's audible-block threshold before the framework sends samples. The controlled calls retain the original socket. The test does not establish a 26.6 ms improvement at the caller.

The [private draft admission screen](development/admission/README.md) looks separately at reducing redundant generation while keeping the protected final request.

## Clarify only when the answer depends on the hearing

[Review evidence and all 144 texts](hearing-policy.csv) · [Sealed prompt comparison](../../bench/hearing_policy.py) · [Shuffled panels](../../bench/text_panels.py) · [Speech follow-up](clarification/PROTOCOL.md)

A separate writer created 48 fictional requests and a separate answer rubric. Half the requests included an explicit one-word disagreement. The others required using the available transcript, notes and any earlier conversation. The request and ordinary context were the only inputs. In each matched group, we randomized three requests using each of the six possible orders once per six groups. Three blinded AI readers divided the cases, with a second reader on the same preselected 12. We required both to pass any disputed criterion. Three of 36 duplicated decisions had a disagreement on at least one criterion.

| Answer model and instruction | Clear controls | Context resolves it | Same result either way | Clarification needed | Overall | First sentence median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Luna Standard, ordinary | 11/12 | 10/12 | 7/12 | 0/12 | 28/48 | 513 ms |
| Luna Standard, revised | 12/12 | 11/12 | 9/12 | 5/12 | 37/48 | 554 ms |
| Sol Fast, revised | 12/12 | 12/12 | 10/12 | 10/12 | 44/48 | 565 ms |

The revision tells the model to answer directly when all plausible readings have the same consequence and ask a precise question if they diverge. With Luna, that gained nine accepted answers and lost none. With Sol and the revision, the gain over ordinary Luna was 16 with no loss. Between the revised policies, Sol gained nine and lost two. The respective paired median changes in first-sentence time were +52, +100 and +9 ms. Differences of medians can disagree with median paired differences.

Even the strongest setting guessed one disputed word, used a distinction that could be hard to hear, reopened an already settled cost and promised a message to an unconfirmed recipient. This deliberately difficult mix cannot predict ordinary call accuracy. It also does not measure how often speech recognition actually exposes the correct alternative. All 144 requests completed and the estimated text cost was $0.08614. No answer in this table counts toward the 500 ms goal.

## Does starting the OpenAI connection earlier help?

The [transport experiment](../../bench/text_delivery.py) used Luna Standard throughout. All three routes used a warm connection for 36 development questions, each presented in balanced random order. Each route had one extra calibration question. The model, question, notes, instructions and generation limits stayed fixed. [Results including ratings](text-delivery.csv)

| Delivery | First token median | First sentence median / p95 | Accepted | Paired first-sentence wins vs plain socket |
| --- | ---: | ---: | ---: | ---: |
| Existing WebSocket | 612 ms | 620 / 2,277 ms | 32/36 | — |
| HTTP event stream | 519 ms | 540 / 1,730 ms | 29/36 | 15/36 |
| WebSocket with context prepared first | 526 ms | 549 / 1,534 ms | 31/36 | 22/36 |

The [HTTP event stream](https://developers.openai.com/api/docs/guides/streaming-responses/) had a lower overall median but lost a paired median of 40 ms. Preparing the notes and system instructions using [WebSocket mode](https://developers.openai.com/api/docs/guides/websocket-mode/) saved a paired median of 25 ms **after** the preparation. Preparation itself had a median duration of 55 ms. It used `generate: false`, received no caller words and returned no answer tokens. Only the immediately preceding response on the same socket was referenced. Response IDs were never written to disk. An overlapped live conversation has no guarantee of the same reuse.

All 111 answer requests and 37 preparations completed. Each arm had nine duplicated reviews, with no disagreements. The host was under heavy contention. Explicit preparation reserved $0.011594 that the meter did not release on a zero-output response. The local estimate including those reservations and calibration was $0.015717. The existing socket remains in use. A 25 ms isolated improvement could not account for most measured late replies.


## Would an India processing endpoint shorten the path?

The [regional processing rules](https://developers.openai.com/api/docs/guides/data-residency) specify Luna Standard and a project in the selected region for India. A [single synthetic text request](../../bench/regional_check.py) to the India Responses endpoint returned **HTTP 401** with a regional eligibility error. There was no reply to time. The test used no caller material, followed no redirect, made no change to the account and retained its full $0.000248 estimate including the regional allowance. [Sanitized result](development/region/result.json)

Separately, the [216-request socket comparison](development/socket-load/README.md) did not establish a consistent tail benefit from a dedicated connection. The [short-answer screen](concise/README.md) and the [post-loss source checks](missed-context/grounding/README.md) address different questions. Only the short-answer instruction is intended to save time on ordinary calls.

## Isolated voice fidelity

The [Flash screen](development/flash-pauses/README.md) found four insertions and one clipped ending across 144 measured clips. Neither an English language setting nor changing a dash to a comma consistently improved the recordings. In the [local voice comparison](development/phonon-sampling/README.md), turning off sampling left all pass judgments unchanged. A repeated word occurred within synthesis itself. A separate [SDK queue test](development/voice-queue/README.md) showed how a complete provider recording can still lose a tail in delivery.


The [decision timing audit](development/decisions/README.md) checks whether an earlier manual acknowledgment, a different capitalization or a delayed second chance to start a draft could move enough replies into range. It found little headroom once existing safety checks and resource limits were retained.

A [second recognition pass over synthesized speech](development/backread/README.md) caught 14 of 17 listener-flagged clips with the smaller decoder, but would have blocked 26 of 199 acceptable clips. Both decoders missed the clipped ending. Keep actual listening checks.

On [three persistent text connections](development/realtime-text/README.md) the existing Luna Standard configuration gave 47 of 48 accepted answers, versus 28 for Realtime 2.1 mini and 46 for Realtime 2.1. It also had the shortest time to a complete opening.

## Can the Mac prepare the prompt during speech?

[Reusing the prompt](development/prefill/README.md) worked on all 144 local requests. The adapted 2B model produced the median first unit in 242 ms after priming. Only 22 of 48 replies passed all quality checks, versus 47 for Luna on the earlier text trial. The 4B model improved to 36 but needed 497 ms at the median before synthesis. Keep the current answer model.
