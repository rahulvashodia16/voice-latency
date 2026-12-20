# How to judge a half-second response

Recorded before running the cloud agent on the public and parcel sets. The development calls influenced the design. The two reserved sets test how well it transfers.

## What counts

Measure both sides on the same clock at the caller. Align the left channel to the supplied recording, including an independent check of its last half-second. Subtract the end of the caller's last spoken sound from the first new voiced region on the right channel. The browser uses a 48 kHz AudioWorklet. The telephone caller records 8 kHz audio at RTP playout. Worker timestamps, provider metrics and the live UI estimate do not set any score.

- A hit requires a correct, responsive start **strictly below 500 ms**, with no false start, overlap, stale speech, invented action or missing part of the requested answer. A clarification must be justified. A deliberately interrupted answer is judged on its audible portion and the recovery is checked separately.
- Keep every planned turn in the denominator. Missing audio, failed calls, invalid alignment, premature audio and answers to the wrong question are misses. Keep startup failures and retries in the run log. Report the raw acoustic median, nearest-rank p95 and count as well as the stricter success rate. Compute timing percentiles on aligned, nonnegative, observed gaps. A fast median still allows slow calls.
- Review the returned audio using an independent Deepgram Nova-3 pass, compare it with each question and the agent's actual output, and investigate discrepancies. The second pass can mishear words too. It runs after the call and cannot affect the response.
- Use the same speaker input and the same optional facts for both workers in paired tests. The worker has no access to the input manifest, future audio, scoring clock or reference text. Start each independent question in a new session. No human microphone capture is required.

## Test sets

| Set | Purpose |
|---|---|
| Travel, repair café and internal pauses | Development, interrupted replies, corrections, timing comparisons and eagerness |
| New AI caller | OpenAI Realtime picks a hobby and asks two follow-ups from the actual returned SIP audio. The agent receives only the call audio. |
| Parcel | Ten-turn transfer test with a different recorded voice, including a corrected weight, an unknown fact and unrelated questions |
| Public speech | All 31 independent questions in the [attributed public set](../../bench/callers/README.md) through both browser workers. Keep the repeated question. |

Use a fixed implementation for the reserved evaluations. If a defect requires a change, retain the original results. Any repeat after examining the results is a development run. The SIP test uses local digest authentication, PCMU and 20 ms RTP packets. Carrier, PSTN and physical microphone or loudspeaker delays are outside the measurement.
