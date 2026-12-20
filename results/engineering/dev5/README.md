# Five strategies on one conversation

[Listen on this machine](Listen.html) · [Scored turns](turns.json) · [Summary](summary.json) · [Stage timings](diagnostics/timing.csv) · [Runtime and dropped previews](diagnostics/runtime.csv)

**One of 100 offers delivered a useful answer in under 500 ms.** Three blinded AI listeners divided the received clips among them. They accepted 93 answers on content and delivery. Two accepted answers lacked valid timing alignment. The sole hit was a Pipecat reply at 476 ms explaining it could not make a payment. The recording has a simulated caller, macOS Daniel. Repeated scripts and varying host load make these development results unsuitable for ranking frameworks or estimating population rates.

## What the caller heard

Each row includes ten questions in each framework, asked within a continuous call. Median and nearest-rank p95 use aligned, nonnegative measured returns. Every offer remains in the rate. [Scoring plan](../PROTOCOL.md) · [Call input](../../../bench/callers/transfer/input.json)

| Strategy | Aligned | Median | p95 | Accepted | Accepted under 500 ms | Estimated call cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Confirmed, wait for permission to write and voice | 19 | 1,211 ms | 1,998 ms | 18/20 | 0/20 | $0.347 |
| Text, allow private writing | 19 | 981 ms | 1,551 ms | 20/20 | 0/20 | $0.345 |
| Early, also request an earlier end | 20 | 851 ms | 1,100 ms | 18/20 | 0/20 | $0.338 |
| Private, prepare voice but keep native end | 20 | 816 ms | 1,170 ms | 20/20 | 1/20 | $0.356 |
| Combined, both changes | 20 | 872 ms | 1,577 ms | 17/20 | 0/20 | $0.405 |

The difference in the benefit of private voice preparation with and without an early end was −5 percentage points, a single observation. No early return was detected. The two invalid alignments were Pipecat confirmed turn 6 and Pipecat text turn 10. The sums of the per-call ledger changes include $0.40 for Deepgram, $1.37358 for ElevenLabs and $0.01683 for OpenAI, before the independent $0.40 Deepgram audit.

## Where the time went

| Strategy | Matching request | Selection | Permission | First token wait | Voice wait | Ready at selection |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Confirmed | +375 ms | +374 ms | +374 ms | 389 ms | 198 ms | 0 |
| Text | −6 ms | +395 ms | +395 ms | 375 ms | 237 ms | 0 |
| Early | +62 ms | +351 ms | +390 ms | 383 ms | 200 ms | 0 |
| Private | +7 ms | +386 ms | +386 ms | 396 ms | 197 ms | 5 |
| Combined | +86 ms | +410 ms | +430 ms | 400 ms | 209 ms | 0 |

The first three columns are median event positions against scheduled caller speech end in the worker trace. First token and first audible PCM waits are elapsed durations from their respective requests. These medians describe overlapping work. Adding them would give a misleading estimate of what the caller heard. In 89 of 100 traces the audio arrived later than permission without a subsequent recorded conditional hold that explained the remaining wait. Audio readiness includes the time needed to generate its text. [Trace analysis](../../../bench/path_analysis.py) · [Matched shifts](diagnostics/shifts.csv) · [Outcome groups](diagnostics/summary.csv)

## Where a wrong word changed the answer

On the fifth question one visitor planned to bring a lamp and asked about also bringing a fan. The notes limit repairs to one item per person. The primary recognizer ended with “lamb” in six attempts. Five replies failed review, including one that offered both words as alternatives. The private Pipecat reply applied the rule successfully despite the error. All four attempts using manual ending split this request. Two had heard “lamp” in the local preview and gave the generator both possibilities. This is one repeated acoustic example. It does not establish that an early end caused the error. An uncertain word can be irrelevant to the decision.

The other two misses were an unnecessary request for the caller's city despite a lack of live weather access, and a broken repeated vowel. All ten immediate corrections to a kettle and all ten later recalls were heard correctly.

## Conditions and limits

All ten sessions recorded audio. Four Pipecat sessions lost local preview at startup. All five LiveKit sessions had it. The operating system's one-minute load at admission ranged from roughly 25 to 107 on ten logical processors. Pipecat ran first, under much higher contention. The host changed while the calls ran. The 100-turn screen cannot establish the relative performance of these policies under comparable load.

The frozen [driver](../../../bench/paired.py) retained source archive digest `28d79d06a516ca379ed7ce8b164103c3accaf247347d55cd1be1f9af5fa2eddf`. The archive, schedule, log and lossless recordings are in `runs/dev5` locally. The [player](Listen.html) contains listening copies that work offline. Caller marks and grades come from the lossless recordings.

## Could faster synthesis alone have saved the late replies?

For 90 accepted but late answers with valid timing, subtract the measured delivery residual from 500 ms. That leaves the worker's deadline for audio. The residual is the measured return gap minus the later of release and the first audible PCM block in the worker trace, relative to nominal caller end. Fix the residual, actual permission and actual time the phrase was sent for synthesis. Then let every delay after the later of permission and submission vanish. This includes any later hold, queuing and rendering time. It is an optimistic diagnostic, not a safe playback proposal.

| At the worker deadline | Late answers |
| --- | ---: |
| Submission already too late, permission in time | 33 |
| Permission too late, submission in time | 5 |
| Both too late | 28 |
| Some time available after both | 24 |

Even that hypothetical change leaves **66 of 90** outside the target. For only 3 of 90 was the excess under 27 ms and less than the audible PCM wait remaining after permission. A 100 ms margin covers 6 of 90 under the same check. The [measured HTTP difference](../GENERATION.md#two-ways-to-deliver-the-same-complete-sentence) came from other requests and varies across trials. The exercise cannot predict any new hit. It provides a reason to prioritize writing the right sentence earlier. [Analysis](../../../bench/headroom.py) · [Per turn](diagnostics/budget.csv) · [Per strategy](diagnostics/budget-summary.csv)


## Would speaking a clause first have changed the outcome?

Only 24 of the 90 useful late openings contained an internal comma, semicolon, colon or dash. Even if the voice service could take the whole clause with the first text delta and all of the wait from that delta to the opening disappeared, the fastest of those 24 would have started at **564 ms**. The median wait from first delta to opening across 74 late useful answers with unambiguous text was just 12 ms. Their median miss was 467 ms. We have no timestamps for individual clause boundaries.

A smaller piece might also reduce synthesis time. Preserving the measured permission, whole opening check, handoff and remaining return time, only one of the 24 could cross even with zero synthesis wait. That reply would need audible voice in under 134 ms, compared with 199 ms observed. The fastest isolated warm whole-sentence requests took 186 ms on the socket and 192 ms on HTTP. Those isolated timings are observations, not a physical lower bound. The evidence favors keeping intact openings. [Per-turn calculations](clauses/late.csv) · [Sensitivity](clauses/summary.csv) · [Text timings](clauses/text_summary.csv) · [Voice timings](clauses/speech_summary.csv) · [Code](clauses/analyze.py)

## Is an earlier recording of the exact answer going to waste?

The worker can reuse an exact spoken phrase within a turn. Its release still needs the selected draft to produce the same phrase, receive permission and supply the correct generation ID. In the 40 combined and private offers, seven earlier drafts produced exactly the same opening before the selected prompt's first token. Two already had matching audio by the time selected text arrived. Three other offers had a potential timing opportunity.

| Private synthesis rule | Sends | Matched opening | Unmatched estimated cost | Extra opportunities at 250 ms |
| --- | ---: | ---: | ---: | ---: |
| Observed | 18 | 13 | $0.052 | 0 |
| First intact opening | 34 | 8 | $0.277 | 0 |
| Observed or first repeat | 19 | 14 | $0.052 | 0 |
| Observed or one-word extension | 22 | 14 | $0.083 | 2 |

The replay kept the speech-input timeline fixed, allowed one voice request per offer, assumed available capacity and tested a 250 ms synthesis wait. It counted a possible crossing if the proposed audio, the selected text, selection and permission could be ready before +500 ms when the original audio was late. This omits downstream delivery and cannot predict a hit. The two extra opportunities came from a repeat of the same question on LiveKit. The extension rule displaced a correct forecast elsewhere. It found no extra crossings on 40 text and early offers or the 151 attributable earlier cloud recordings. [Replay](reuse/replay.py) · [Admissions](reuse/admissions.csv) · [Matched phrases](reuse/earlier.csv)

## What can transport changes still save?

The worklet started the microphone sequence and the caller recording on the same sample. All 87,865 decoded microphone packets were 10 ms long. We found no sequence gaps. An amount of audio equal to the largest whole 20 ms multiple was sent to recognition in each call. Five calls ended with a 10 ms remainder.

Where the worklet reported no discontinuity and the end was aligned, the input cursor at confirmation had to be at least the latest selection's received time minus its quiet duration plus the quiet duration at confirmation. Further sound can only advance the last-sound position. Against the caller's end sample, **80 of 89** such turns had already consumed 500 ms or more by then. In combined, three of 20 reached 500 ms at selection and 17 had reached it at confirmation. This is a lower bound on input consumed, independent of when the framework sent audio.

For 42 turns with the selected audio prepared by confirmation, the median upper bound on remaining time to the recorded return was 109.5 ms. It includes all remaining work and buffering. The first voiced submission in each of the ten calls reported at most 9.24 ms of queued audio. The configured 60 ms queue is a capacity. No fixed 60 ms prefill is evident. Browser concealment counters rose in 13 of the 98 aligned intervals. Counter deltas span whole intervals and cannot identify individual onset damage. [Transport audit](transport/analyze.py) · [Results](transport/summary.txt)
