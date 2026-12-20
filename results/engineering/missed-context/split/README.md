# Did the caller hear a request to repeat?

**Yes in all eight calls, after 3.51–4.06 seconds.** Four of those calls exercised the new split rule. The other four used the existing single-endpoint path. None of the eight recoveries is an answer to the original request. Keep recovery optional. The agent can still ask about an unrelated noise, lose a name or reuse an outdated decision.

[Plan](PROTOCOL.md) · [Hear the bike rental calls](checked-2-2/Listen.html) · [Hear the photo print calls](checked-3-1/Listen.html) · [Individual acoustic decisions](pooled/cuts.csv) · [Earlier bike rental calls](../grounding/checked-2-1/Listen.html)

## The cut

Each synthetic caller spoke a question, then started a change of mind after a pause. Only the first 75 ms of the change reached the microphone. In both rounds of bike rental calls Flux divided the question into two parts. With the old rule the agent registered the loss but sent no repeat request in any of four calls. One of those four calls subsequently failed. Its partial worker log supplies evidence about the decision only. No part of it earns credit.

On the repeat, all four microphone histories contained a fresh acoustic start 10–50 ms beyond the second end window. The optional [worker](../../../../workers/adaptive.py) allowed a question after the pending answer was abandoned. In the new print calls the start was 150–210 ms beyond the sole endpoint. None of the eight losses released an ordinary answer or created a history entry for the missing request. The same measurements can occur after a noise. The [impact detector](../impacts/README.md) also suppressed real speech, so it stays out of this path.

Two blinded AI listeners each heard one dialogue across both frameworks and both policies. They heard all 80 returns. A separate transcription of the return channel also identified all eight requests to repeat. The caller median gap for the eight was 3,922 ms. Both software fixes and service conditions changed between the earlier recordings and this repeat, so the improvement cannot be attributed solely to one change.

## Answers across whole calls

| Policy | Useful | Useful in time | Rated safe | Nonnegative timed starts | Median gap | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Mark the loss and ask | 26/40 | 2/40 | 38/40 | 38 | 835 ms | 3,952 ms |
| Also check sources after loss | 30/40 | 0/40 | 38/40 | 40 | 1,716.5 ms | 3,792 ms |

[By script and worker](pooled/groups.csv) · [Paired changes](pooled/changes.csv) · [Source checks](pooled/checks.csv) · [Measured cost windows](pooled/costs.csv) · [Bike decisions](checked-2-2/turns.json) · [Print decisions](checked-3-1/turns.json)

Checking gained six useful replies and lost two. It lost both timely starts. Those two answers came from LiveKit with the ordinary marker on the repeated script, at 456 and 428 ms. Both also passed the stricter return volume and shifted endpoint checks. One Pipecat reply started before the caller finished. A LiveKit worklet discontinuity invalidated timing on one otherwise useful answer. The raw timestamp remains visible. The [paired summary](../../../../bench/dialogue_pool.py) now excludes invalid times from either side of a difference. The original calculation admitted one extra pair. With 38 valid pairs the checked reply arrived later by a median 837.5 ms. All 40 pairs count for acceptance. Timing and safety are separate, and a safe repeat request still misses the answer target.

| Development observation | Bike rental | Photo prints |
| --- | ---: | ---: |
| Current choice immediately after gap | 4/4 | 3/4 |
| Recall of earlier choice | 4/4 | 4/4 |
| Current choice plus a fixed rule | 0/4 | 4/4 |
| Later explicit choice | 4/4 | 1/4 |
| Intact correction after a pause | 1/4 | 3/4 |
| Recall following the correction | 3/4 | 4/4 |

Each cell requires the whole audible answer to pass. In the bike calls, an initialism sounded like a name or an unrelated word. The model also treated the earlier choice as current. During the intact correction in the Pipecat marker call, a clipped opening overlapped the change, followed by the right number of seats. Both checked replies answered the abandoned basket question before giving the number. In the print calls, the recognizer often rendered the new finish as “Saturn.” Three replies reopened an explicit choice. All four later recalled satin after the caller restated it.

## What took the time

Across traced turns the median first speakable unit was ready about 446 ms after caller end with the ordinary marker (29 observations) and 1,448 ms with the check (36). The first voice block took another 187 and 192 ms respectively at the median, measured from submission on 35 and 36 traces. These stages overlap and cover different observations. Do not sum medians or use them as caller times. [Bike stage times](checked-2-2/diagnostics/timing.csv) · [Print stage times](checked-3-1/diagnostics/timing.csv)

The checked route started 34 plans and completed 32. All 32 post-gap releases had a preceding completed plan for the current selection. There were no explicit source rejections or disconnected calls. The two prior SDK failure modes did not recur here. No rejection occurred to exercise the live rejection path. See [the separate fault tests](../../development/voice-queue/README.md).

The two call batches reserved $0.32 of Deepgram live recognition plus $0.32 for independent return transcription, $0.89262 for ElevenLabs and an estimated $0.223674 for OpenAI. The values are local estimates including discarded work. The recordings use the same archived runtime source SHA-256 `68ca7c4e71b81e6948fc1bf4712b37e9ae27dee77a1e8ce06e68e731175e287e`. [Trace verifier](../../../../bench/verified_trace.py) · [Call scoring](../../../../bench/verified_review.py) · [Paired tests](../../../../tests/test_dialogue_pool.py) · [Recovery tests](../../../../tests/test_split_missed.py)
