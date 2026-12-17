# Half Second

**Can a caller hear a useful answer in under 500 milliseconds?** Both three-stage agents missed the target on the fixed test. LiveKit answered in a median **1,871 ms** and Pipecat in **1,928 ms** when replies were valid. That is 1,371 and 1,428 ms over the goal. The language-model wait alone was typically longer than half a second.

**Where half a second was possible.** Longer office-hours questions let the model prepare a fresh reply while the caller was still speaking. Playback waited for the final transcript. On 12 new questions including corrections and unrelated requests, LiveKit achieved a **422 ms** valid median, with **6/12** correct and under 500. Pipecat reached **700 ms** and **3/12**. Both cut in once. All nine fast answers involved office hours.

**What I would use.** I would pilot LiveKit with early text generation for mixed requests. It avoided talking over callers on the fixed test. Pipecat stopped its own speech sooner when interrupted. The speed difference between frameworks was inconclusive. For either one, the next priorities are faster model responses and preventing invented schedule details.

**What happened on a call.** All 40 local SIP calls connected and ended cleanly. LiveKit gave 20 valid replies out of 20 with a median wait of 1,897 ms. Pipecat gave 17 out of 20 at 2,009 ms. A further 120 turns tested the audio format and the effect of added network delay. These tests required no number. A public carrier and handset would add parts of the path that remain unmeasured.

[Demo](results/Demo.mp4) · [Presentation](results/Findings.pdf) · [Interactive recordings](results/Listen.html) · [Reproduction steps](README.md)

[Method](#what-ran) · [Eagerness](#eagerness-and-time-to-first-audio) · [Fresh questions](#repeat-on-12-fresh-questions) · [Phone paths](#telephony-without-a-phone-number) · [Engineering notes](#engineering-lessons)

## Held-out results

The primary goal was a valid-answer median below 500 ms. The stricter all-attempt score also penalizes wrong answers, interruptions and missing measurements. Every latency in the tables is in milliseconds. Here p95 is the delay at or below which 95% of the specified replies began.

| Worker | Attempts | Timed | Valid | Valid p50 | Valid p95 | Valid max | Best valid | Early | Correct under 500 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| LiveKit B2 | 120 | 119 | 110 | 1,871 | 2,704 | 3,323 | 1,122 | 0 | 0/120 |
| Pipecat B1 | 120 | 119 | 107 | 1,928 | 2,805 | 3,471 | 1,362 | 3 | 0/120 |

All 240 returned audio. One clock discontinuity per worker made two timings unusable. Including incorrect and premature replies, median / p95 time to first speech was **1,854 / 2,716** for LiveKit and **1,924 / 2,747** for Pipecat. The first-content proxy gave the same numbers. Browser output-clock estimates for valid replies were 1,894 and 1,951 at the median. The headline uses the digital caller gap.

**How consistent was the difference?** On 102 pairs with valid replies on both sides, Pipecat took a median 112.5 ms longer. The 95% block resampling interval ran from −39 to +203 ms. The ordering reversed in one block, and the interval includes zero. There is insufficient evidence to declare a general speed winner.

| Block | LiveKit valid | LiveKit p50 | Pipecat valid | Pipecat p50 | Valid pairs | Paired difference |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 22/24 | 2,019.5 | 22/24 | 2,120.5 | 21 | +53 |
| 2 | 21/24 | 2,108 | 22/24 | 1,883.5 | 21 | −146 |
| 3 | 23/24 | 1,999 | 21/24 | 1,795 | 20 | +39 |
| 4 | 22/24 | 1,662 | 21/24 | 2,027 | 20 | +241.5 |
| 5 | 22/24 | 1,821 | 21/24 | 1,850 | 20 | +149.5 |

### Where quality broke down

Each category had 20 attempts per worker. LiveKit and Pipecat both passed the requested-fact check on 20 direct questions, 20 noisy questions and 20 paused questions. On corrections LiveKit gave 20 valid answers and Pipecat 17. On short acceptances they gave 16 and 15. On ambiguous requests they gave 14 and 15. [Full category data](results/categories.csv)

* **Premature speech.** All three Pipecat overlaps occurred on the same Monday-to-Thursday correction with a 900 ms pause. The initial speech came 688, 596 and 779 ms before the caller finished, in T279, T331 and T392. All three eventually gave the correct Thursday answer. Each counted as a failure. Multiple recognition events alone did not invalidate a turn.
* **Conversation context.** Each worker gave nine wrong answers. The agent sometimes assumed the Thursday slot when the caller asked “Can you do that day?” Other calls lost the meaning of “Sure” after an explicit offer. The priority is to preserve the offer and ask for missing context before making commitments.
* **Unsupported claims.** All 80 direct and noisy hours answers introduced a recurring schedule such as “daily” or “Monday through Friday.” Pipecat also claimed that a slot was booked on T233. There is no booking tool. The primary rule checks the requested fact. Excluding all flagged replies leaves **70/120 LiveKit** and **66/120 Pipecat**. The under-500 score remains zero. A deployment should validate the entire reply against explicit facts before speaking.

### Where the time went

| Median interval | LiveKit | Pipecat |
| --- | ---: | ---: |
| Framework ready after worker boot | 160 | 174 |
| Recognizer packet spacing | 39.9 | 40.0 |
| Last loud sample at worker to final turn decision | 549 | 512 |
| Model request relative to final decision | −104 | −39 |
| Model request to first exposed text | 807 | 895 |
| First exposed text to first synthesis input | 124 | 117 |
| First synthesis input to first PCM | 194 | 196 |

Stage medians use available events and overlap. A negative start means generation began before the recognizer finalized the turn. The speech detector used for the worker diagnostic is coarser than the caller's waveform measurement. Model time includes the network, provider queue and, in Pipecat, any delay before text is released to the rest of the pipeline. It does not isolate model compute. Changing only the end-of-turn threshold cannot reliably make up the shortfall.

Each worker received an early proposal on 120/120 trials. LiveKit started 148 model requests and recorded cancellations on 8/120 turns. Pipecat started 147 and recorded cancellations on 10/120. There were 17 completed LiveKit generations without a matching answer event, totaling 173 reported output tokens, and three for Pipecat totaling eight tokens. This is a proxy for unused output. It misses partial canceled streams and cannot prove precisely which words reached a speaker.

## What ran

A TypeScript caller published a prerecorded question into a fresh local LiveKit room. The Python controller selected one worker for that room. The caller and returned voice were captured on separate channels. Providers received real streaming requests. No phone number, real appointment, customer recording or saved answer was used.

```text
Caller → local LiveKit room → LiveKit Agents or Pipecat
       → Deepgram Flux → GPT-4.1 mini → ElevenLabs Flash
       → same room → decoded audio at the caller
```

Both workers used `flux-general-en` at the [India endpoint](https://developers.deepgram.com/trust-security/your-data), mono 16 kHz PCM in 40 ms chunks. The model used streaming Chat Completions at temperature zero with a 32-token output cap. Both speech adapters used the stock George voice, `eleven_flash_v2_5` at 24 kHz PCM and normal speed. The identical prompt described a desk open from nine to five and one Thursday appointment at three. Short acceptances had a previous offer. Ambiguous questions had no previous offer and called for clarification. The task used no tools or booking API.

**What changed between frameworks.** [LiveKit Agents 1.9.4](workers/livekit/agent.py) used an `AgentSession` with [STT turn detection](https://docs.livekit.io/agents/logic/turns/tuning/), no extra minimum endpointing delay and explicit participant selection. [Pipecat 1.18.0](workers/pipecat/agent.py) used [LiveKitTransport](https://docs.pipecat.ai/api-reference/server/services/transport/livekit), Flux's own turn strategy, user aggregation, the streaming LLM, voice synthesis, transport output and assistant aggregation. Forced VAD endpointing was disabled. Each had a separate Python 3.12 environment because their LiveKit API dependencies have incompatible major versions. They shared LiveKit RTC 1.2.1, OpenAI Python 3.72.0 and the local media server. The comparison includes adapter behavior, queues and remote services.

**Preflight.** On one short question, three [Deepgram probes](results/flux-pilot_samples.jsonl) per endpoint at 20, 40 and 80 ms sent batches produced final decisions 67–227 ms after speech on the India endpoint and 303–800 ms on the default endpoint. This motivated the endpoint choice. The test was too small to estimate a regional advantage. A separate [model pilot](results/model-pilot_samples.jsonl) queried four models three times each. The first request had a cold connection. The pilot did not establish a winner, so both workers kept the planned GPT-4.1 mini.

### How timing and correctness work

* **Start.** The fixed corpus uses macOS synthetic voices. Each file has a labeled speech end before trailing silence and before any background noise was added. I checked the [end markers for all 61 files](results/CallerBounds.png). Six categories cover direct questions, short replies, internal pauses, corrections, ambiguity and noise. The main set used four voices at 156–192 words per minute and planned pauses of 300, 600 or 900 ms. The noise condition added stationary Gaussian noise at about −49 dBFS. Speech was roughly 32–36 dB above it. This was a mild test. Competing speakers and street noise remain untested.
* **Stop.** One Web Audio worklet captures the outgoing samples and decoded return audio on a shared 48 kHz timeline. The detector computes energy every millisecond, requires sustained activity in 10 ms windows and backdates to the first voiced sample window. The gap in ms is `1,000 × (reply frame − caller end frame) / sample rate`. Negative values mean the agent talked over the caller. Browser render estimates are secondary. Headless playback does not establish the acoustic delay at a listener's ear.
* **Scoring.** First speech counts detectable output. First content uses speech onset when the recorded reply has text and no recognized filler prefix. This is an onset proxy, without word-level forced alignment. A deterministic [fact check](bench/scoring.py) requires the requested time, an appropriate clarification or the corrected appointment. It also rejects the wrong day, certain negations and questions instead of confirmations. A valid response must have audible speech, pass this rule and have no overlap, duplicate, interruption, clock error or timeout. The strict goal is a valid answer starting at or after zero and before 500 ms. An attempt remains in the denominator even if audio is missing. A separate flag catches some unsupported days and booking claims. Neither check is a full semantic judge.
* **Calibration.** The [digital timing control](results/calibration_results.json) recovered scheduled pulses at −100, 100, 450, 499, 500, 501 and 750 ms exactly. Separate unit tests cover clicks, silence and quiet signals. [Threshold review](results/Review.html) shows the seeded 10% sample per phase and near-boundary trials. [Sensitivity results](results/detector.csv) halve and double the noise floor.
* **Clock integrity.** Nine screening calls and one Realtime call hit an early version of the recorder's discontinuity check. Those recordings are absent and the attempts count as failures. For confirmation the worklet retained repeated render blocks for inspection. Scoring rejects discontinuities touching the measurement interval. One repeat in the silent lead-in of T379 added 128 samples to both saved tracks. I aligned the caller boundary by those 128 samples and verified every caller sample through that boundary to within one 16-bit count. Its gap moved from 1,992 ms to 1,989.33 ms. Keeping or removing this trial leaves the conclusion unchanged. Occupied wall time, setup time, model time and the caller's gap use different boundaries. No network time is subtracted.

### Experiment design

The original [schedule](bench/plan.csv) has 396 turns. Seed 20261217 fixes order. Screening used 12 development questions per setting and worker. Realtime used the same 12 per level. Confirmation used 24 different recordings repeated over five matched blocks, with both workers receiving the same audio. Each trial used one conversation and fresh history. Repeated prompts reduce sampling independence. The result describes this device, deployment, network and synthetic English task.

Before the held-out run the [selection rule](bench/freeze.py) excluded stale corrections and additional cutoff cases on pauses or revisions relative to baseline. It ranked remaining settings by the share meeting the goal, then valid p95 and synthesis and request counts as cost proxies. The [saved decision](results/freeze.json) selected LiveKit B2 and Pipecat B1 before the first confirmation request. These are comparisons of two selected configurations. The equal-setting tests in screening give the cleaner framework comparison.

For the paired gap I subtracted the two valid latencies on the same clip within the same block. The interval uses all 3,125 ordered ways to resample the five complete blocks with replacement, recomputing the median for each. The small number of blocks limits precision. The comparison excludes pairs with either answer invalid, while every attempted turn contributes to success rates.

## Eagerness and time to first audio

An earlier **prediction** lets the model start while the caller may continue. A lower [final threshold](https://developers.deepgram.com/docs/flux/configuration) changes when the service is willing to hand over the turn. Neither is the same as OpenAI's [semantic VAD eagerness](https://developers.openai.com/api/docs/guides/realtime-vad) setting.

| Mode | Final / early confidence | LiveKit TTFA | Valid | Early | Pipecat TTFA | Valid | Early |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 0.70 / off | 1,741 | 10/12 | 0 | 1,768 | 9/12 | 1 |
| B1 | 0.70 / 0.60 | 1,574 | 10/12 | 0 | 1,703 | 9/12 | 0 |
| B2 | 0.70 / 0.40 | 1,731 | 11/12 | 0 | 1,793 | 10/12 | 1 |
| C1 | 0.50 / off | 1,811 | 10/12 | 0 | 1,606 | 7/12 | 1 |
| C2 | 0.90 / off | 2,267 | 10/12 | 0 | 2,255 | 11/12 | 0 |

TTFA is median signed time to first speech in milliseconds among timed returns, including premature and incorrect ones. **0/120** attempts passed. The fallback was 5,000 ms across all settings. B2 improved LiveKit by 195 ms over A on 10 jointly valid pairs. Pipecat B2 was 283 ms slower on eight pairs and cut into a new pause case. Pipecat C1 illustrates the danger of optimizing speech onset alone. It had the lowest raw median for that worker and only seven valid replies.

**An audible failure.** On T020 the caller said “Can I come on Tuesday? Sorry, Thursday at three.” Pipecat began “Only…” 1,063 ms before the correction ended. The eventual Thursday answer did not rescue the trial. Compare T037 and T038 in the [player](results/Listen.html) for a correction both handled successfully.

**What the thresholds themselves changed.** Holding final confidence fixed at 0.70, lowering the prediction threshold from 0.60 to 0.40 saved 244 ms for LiveKit across ten jointly valid pairs. The same change cost Pipecat 206 ms across eight. With prediction off, raising final confidence from 0.50 to 0.90 cost 396 ms for LiveKit across ten pairs and 305 ms for Pipecat across seven. These are within-question differences on a single small development block.

### Direct speech control

LiveKit carried `gpt-realtime-mini` with the Marin voice and semantic VAD. The returned session configuration verified the requested setting on all 36 trials. This model generates speech directly, so its timing cannot be assigned to the three cascade stages.

| Eagerness | Median TTFA | Valid median | Valid p95 | Valid | Early | Under 500 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Low | 1,936 | 1,835 | 3,366 | 10/12 | 0 | 0/12 |
| Medium | 1,844 | 1,834 | 2,843 | 10/12 | 0 | 0/12 |
| High | 1,909 | 1,945 | 2,357 | 10/12 | 1 | 0/12 |

High started speaking 1,222 ms early on T144. On eight jointly valid high–medium pairs the median difference was +59 ms. Low–medium was −17 ms on eight pairs. The sample does not support promising that higher eagerness will answer faster.

## What made half a second possible

### Turn on early speech synthesis alone

I paired LiveKit B2 with E on 12 development recordings. Both allowed the language model to start early. E also let the voice service work before confirmation.

| Setting | Valid | First audio | Valid p50 | Valid p95 | Valid max | Under 500 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B2 · text | 10/12 | 1,762 | 1,881.5 | 2,275 | 2,308 | 0/12 |
| E · text and speech | 11/12 | 1,857.5 | 1,866 | 4,277 | 5,677 | 0/12 |

E was 143 ms faster at the median on ten jointly valid pairs. Its median prediction lead was just 26 ms. No E response had audio ready before confirmation. This run provides little evidence that earlier synthesis caused the paired difference. Each setting started 16 model requests. E submitted 628 characters for speech and B2 submitted 571.

A short “Yes” caused the biggest failures. In E013 the recognizer took 4,136 ms after the worker's last loud sample to finalize. E014 had no recognized turn or audible reply. I found a detector bug when its 16-bit track peaked at only two counts. The original scale check treated that as floating-point audio and classified noise as an overlap. The detector now uses the array type. Rescoring changed E014 to silence. It remained a failed attempt. The original 396 results, screening choices and subsequent draft comparisons were unchanged.

### Can a fresh reply be ready before the caller stops?

A longer question can carry its meaning in the first few words. “When do you open the office for appointments in the morning?” already signals the request by “open.” I tested a small [rule for office hours](workers/anticipate.py) on a separate set of eight long hours questions, two revisions and two appointment questions. It examines live text alone. It has no access to the file name, recording length, expected answer or labeled end time. Each answer uses a new model request and new synthesized speech.

* **N** converts a recognized hours question to a concise, standard question when the transcript becomes final.
* **F** applies the same conversion while the user is speaking. It starts generating a draft early. Only a matching final question can use that draft. Unrecognized requests follow the ordinary three-stage path. LiveKit can prepare speech while waiting. Pipecat holds the text before synthesis.
* **G** also tolerates incomplete words when the transcript is changing. Explicit corrections can cancel the draft. After at least 640 ms of preparation, a matching question with seven or more words, a plausible ending and at least 70 ms of quiet, it can [ask Deepgram for a final transcript](https://developers.deepgram.com/docs/flux/configuration). It still waits for the service to finalize. The [pause check](workers/endpoint.py) runs on incoming 16 kHz audio, before the caller recording is scored.

All three variants used final confidence 0.50. F and G configured 0.40 for early predictions and used the text rule to choose when to prepare. The first test compared N with F. A second run interleaved F and G on the same audio. The two F runs show how much a small sample can move.

| Test | Worker | Mode | Valid | Early | Valid p50 | Valid p95 | Under 500 | Under 500 at estimated playout |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First | LiveKit | N | 10/12 | 0 | 1,428 | 1,859 | 0/12 | 0/12 |
| First | LiveKit | F | 11/12 | 0 | 1,222 | 1,731 | 2/12 | 2/12 |
| First | Pipecat | N | 11/12 | 0 | 1,359 | 2,171 | 0/12 | 0/12 |
| First | Pipecat | F | 10/12 | 1 | 1,221 | 2,262 | 1/12 | 1/12 |
| Second | LiveKit | F | 10/12 | 1 | 1,223 | 1,565 | 3/12 | 2/12 |
| Second | LiveKit | G | 11/12 | 0 | **451** | 1,422 | **7/12** | **7/12** |
| Second | Pipecat | F | 11/12 | 0 | 1,385 | 1,891 | 3/12 | 2/12 |
| Second | Pipecat | G | 11/12 | 0 | 603 | 1,671 | 3/12 | 2/12 |

Across ten jointly valid pairs per worker, F saved a median 80 ms for LiveKit and 103.5 ms for Pipecat over N. G saved 153 ms over F on ten LiveKit pairs and 104 ms on eleven Pipecat pairs. The difference between two group medians can be much larger than the median improvement on matched questions.

**Why some answers were fast.** On the eight hours questions in the second run, both G workers started the model about 2.25 seconds before the final signal. LiveKit had its first uncompressed audio a median 1,296 ms **before** confirmation. Pipecat got its first text after 730 ms, held it a further median 1,485 ms, then received audio a median 182 ms **after** confirmation. The caller heard LiveKit after a median 354 ms and Pipecat after 558 ms. LiveKit passed 7/8 and Pipecat 3/8. The release of speech explains part of that difference. Their model requests, interaction with the recognizer and network waits also varied.

**What the pause check changed.** Deepgram reported a manual end for five of seven LiveKit requests to finish early and three of five Pipecat requests. On Q012 the model itself finalized the turn. The LiveKit draft was ready about 1.25 seconds before that, and the caller recording measured 176 ms. The pause signal cannot take sole credit. G also changed draft retention. Q027, Q047 and Q048 were below 500 on the digital clock and above it at estimated playout. **Q027 is inconclusive** because a quiet final syllable shifts its gap from 492 to 516 ms when both energy thresholds vary. The primary table retains the fixed marker. Counting it as a miss drops LiveKit F from 3/12 to 2/12 in the second test.

**Failure cases.** The recognizer repeatedly garbled “Thursday at three” in `extra-11`. Both frameworks then asked for the day. In X041 Pipecat spoke 1,109 ms early during a correction. In Q036 LiveKit started 427 ms before the end. A matching final transcript can still represent only part of the caller's sentence. Listen to [X024, X040 and the failures](results/Listen.html) to compare them.

### Repeat on 12 fresh questions

I froze the G rule for this follow-up. Each agent received eight new hours questions, two changes of intent and two questions outside the rule. The new scripts used the same voices and a deliberately limited vocabulary. This is a single block, with no independent F control. It tests whether the observed speed repeats on similar phrasing.

| Worker | Valid | Median first audio | Valid p50 | Valid p95 | Valid max | Early | Under 500 | At estimated playout |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| LiveKit G | 11/12 | 417 | **422** | 1,540 | 1,596 | 1 | **6/12** | 6/12 |
| Pipecat G | 10/12 | 618.5 | 700 | 1,955 | 2,001 | 1 | 3/12 | 2/12 |

**How far it carried.** The valid-answer median on hours alone was 398 ms on LiveKit and 585 ms on Pipecat. Each returned seven valid answers on those eight questions. All nine sub-500 replies were in this category. Neither agent passed on a revision or fallback. The voice output-clock estimate moved LiveKit's overall valid median to 443 ms and Pipecat's to 720 ms. Pipecat V006 took 475 ms in the digital recording and 500.41 ms on that estimate.

**Inspect the fastest answer.** V024 was a complete “Five PM” after a question about picking up paperwork. The model request began 1,942 ms before confirmation. The first audio chunk was ready 1,013 ms before it. The transcript matched through the word “paperwork.” The recording shows a 60 ms gap, with 54–74 ms when both detection thresholds vary and 88 ms at estimated playout. This is a best case. It does not mean the three remote services ran in 60 ms.

**Inspect the failures.** In V007 and V008 the recognizer finalized before “today.” LiveKit spoke 137 ms early. Pipecat started 7 ms after the end and answered twice. On V022 Pipecat began “Five” 979 ms before the caller finished correcting the question. It eventually said nine. Each failure followed a model-triggered end. Each worker requested early finalization five times, but the service only reported one manual end per worker. Tightening the local silence check alone cannot fix this.

The [recordings](results/Listen.html) include these examples. The result justifies another pilot of early drafts for read-only questions. It does not establish a general half-second service level.

## What happened when the caller interrupted

The caller first asked when the desk closed. The worklet played “Sorry, what time do you open?” 300 ms after the first strong sample of the agent's reply. The quieter start of a word can come a little earlier, which is why the measured delay to interruption differs from 300 ms. Each agent faced five interruptions.

| Worker | Caller interrupted after | Previous speech stopped after | Interrupted first reply | Correct recovery | New reply after correction |
| --- | ---: | ---: | ---: | ---: | ---: |
| LiveKit B2 | 310 ms | 1,411 ms | 0/5 | 5/5 | 1,472 ms |
| Pipecat B1 | 307 ms | 726 ms | 5/5 | 5/5 | 1,509 ms |

These are medians from the recording. Stop time runs from the caller's interruption to the end of the previous speech. The interruption column uses each worker's answer flag. Recovery requires new speech after the correction and a final answer containing nine. These ten turns have their own score and stay out of normal success rates.

Listen to the first pair, [Pipecat I01](results/audio/I01.wav) and [LiveKit I02](results/audio/I02.wav). Pipecat cut off its reply. LiveKit finished the closing-time sentence while the caller spoke. Both recovered the requested hour. LiveKit also added “daily” to all five corrected answers. The original replies differed in length, so the observed gap includes both cancellation behavior and what the agent was saying.

## Telephony without a phone number

I used four routes on the same Mac. Each worker received the same simple, noisy, paused and corrected questions in five blocks per route. That makes 20 attempts per worker and route. Every turn had its own room. Splitting the planned four-turn calls into individual trials gave 40 SIP calls. This kept history equal and measured setup repeatedly. It leaves long-call behavior unknown.

| Path | What traveled between caller and room |
| --- | --- |
| PCM | Local WebSocket, 16 kHz uncompressed audio in 20 ms frames |
| Phone codec | Same gateway, 8 kHz G.711 μ-law audio in 20 ms frames |
| Added delay | Phone codec with 50 ms each way, uniform jitter of ±8 ms and a 1% chance of replacing a frame with silence in each direction |
| SIP | An authenticated call to a local [LiveKit SIP bridge](https://github.com/livekit/sip/tree/v1.29.0), with 8 kHz PCMU over RTP |

**Check the measurement first.** The [WebSocket control](results/phone_calibration_results.json) sent a known reply 200 ms after the gateway received the frame containing the last caller sound. Median caller gaps across four questions were 211 ms, 211.5 ms and 311 ms. Adding 100 ms of round-trip delay moved the observed median by 99.5 ms versus the clean phone codec. The simulation models [bidirectional Media Streams message formats](https://www.twilio.com/docs/voice/media-streams/websocket-messages) locally. It does not use Twilio infrastructure.

**Which parts were real?** The [SIP test](bench/sip.py) sent an INVITE, handled the authentication challenge, negotiated PCMU and played back returned RTP. Each call used a [trunk and room dispatch rule](https://docs.livekit.io/reference/telephony/sip-api/) restricted to this machine. The worker was selected and prepared before dialing. The build binds the bridge's media socket to loopback. The separate [SIP control](results/sip_calibration_results.json) verified bidirectional audio and clean hangup.

For both test clients the timeline starts with scheduled caller samples and ends with the first voiced sample in a sequential return buffer, allowing for packet arrival times. The media service was local while the speech and language providers were remote. The phone controls use their own software clock. I compare paired differences within the phone experiment and avoid subtracting a browser measurement with a different clock and playout path.

**Why a 91 ms response failed.** In G023, the caller paused in “Can I come on … Thursday at three?” Pipecat began a clarification and the listener got only “Which.” The recognizer split the question in two. There were no missing RTP sequence numbers. A new model request began, but the recording stopped before a replacement answer. The standard recorder stops after 1.12 seconds of quiet following return audio once caller speech has ended. It measures the immediate failure and can miss a later recovery. The deliberate interruption experiment uses a different, explicit correction boundary.

**A silent return.** On G075 the LiveKit log contained the correct opening hour and a voiced synthesis chunk. The 8 kHz WebSocket caller received 630 return frames with no intentional drops. None contained speech. Its largest sample was eight counts on a 16-bit scale. The trial failed. The existing events cannot locate the loss between synthesis and the listener. This was a reason to add an output probe to the two subsequent interface checks.

**Why the score can be conservative.** Pipecat again split the same paused sentence in G119. It logged an interrupted “Which” followed by a complete answer. The SIP recording contains only one sustained speech region, starting 2,356 ms after the caller. The fixed scorer rejects interrupted or multiple answer events, even if the first fragment never reaches the listener. Giving credit for the later answer would add one valid reply and no sub-500 success.

### Phone results

| Worker | Route | Valid | Median first audio | Valid p50 | Valid p95 | Valid max | Early | Under 500 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| LiveKit | 16 kHz PCM | 20/20 | 1,933 | 1,933 | 2,374.9 | 2,393 | 0 | 0/20 |
| LiveKit | 8 kHz PCMU | 18/20 | 1,917 | 1,941.5 | 2,856 | 4,216 | 1 | 0/20 |
| LiveKit | PCMU + delay | 20/20 | 1,883.5 | 1,883.5 | 2,653.2 | 2,714 | 0 | 0/20 |
| LiveKit | Local SIP | 20/20 | 1,897 | 1,897 | 2,356.6 | 2,387 | 0 | 0/20 |
| Pipecat | 16 kHz PCM | 20/20 | 1,836.5 | 1,836.5 | 2,513 | 2,570 | 0 | 0/20 |
| Pipecat | 8 kHz PCMU | 18/20 | 1,694 | 1,770 | 2,385.8 | 2,515 | 2 | 0/20 |
| Pipecat | PCMU + delay | 20/20 | 2,113 | 2,113 | 2,777.2 | 2,838 | 0 | 0/20 |
| Pipecat | Local SIP | 17/20 | 1,974 | 2,009 | 2,672.2 | 2,837 | 1 | 0/20 |

Each difference below uses prompts answered validly on both routes. A positive difference means the first path was slower. Brackets give the 95% block resampling interval in milliseconds, followed by the number of valid pairs.

| Route difference | LiveKit | Pipecat |
| --- | ---: | ---: |
| 8 kHz PCMU minus 16 kHz PCM | +102 [−19, +135.5] · 18 pairs | +62.5 [−18.5, +83.5] · 18 pairs |
| PCMU + delay minus 8 kHz PCMU | −27.5 [−276, +113] · 18 pairs | +176 [−109, +377] · 18 pairs |
| Local SIP minus 8 kHz PCMU | −16 [−42, +51] · 18 pairs | +258 [+83, +268] · 15 pairs |
| Local SIP minus 16 kHz PCM | +41 [+2.5, +67.5] · 20 pairs | +198 [−70, +437] · 17 pairs |

Across 40 SIP trials the client verified 40 authentications and 40 successful hangups. It received 17,766 RTP packets and detected 0 missing sequence numbers. The initial INVITE through call acceptance took 78.6 / 217 ms at p50 / p95. Worker readiness was measured separately before dialing. On the delayed WebSocket route, silence replaced 148 of 17,664 outbound frames and 192 of 17,779 inbound frames.

**How much did the phone path change the wait?** Switching from uncompressed WebSocket audio to SIP added a median 41 ms on the 20 matched LiveKit questions. For Pipecat the estimate was 198 ms, with a wide interval that includes zero. Comparing the two 8 kHz paths instead gave a larger Pipecat difference of 258 ms across 15 pairs. Three Pipecat SIP failures came from the same paused question. Restricting the analysis to jointly valid replies changes which questions count.

The timed control picked up the extra round trip cleanly. The full agent test gave a change of −27.5 ms on LiveKit and +176 ms on Pipecat under the combined delay, jitter and loss condition. Both intervals include zero. Variation in turn decisions and remote requests was large enough to mask the imposed delay. These figures cannot estimate the cost of a carrier connection.

**One ambiguous overlap.** In G089 the return track has a brief burst while the caller corrects the day. The standard detector found 10 ms of activity starting 813 ms before the caller stopped. At twice the threshold it missed the burst and detected the main reply 2,780 ms after the caller stopped. The trace also contains an interrupted draft. The overlap label depends on the detector, and either measurement fails the half-second test.

## Checks on the evidence

The [trial table](results/attempts.csv) keeps all **710 attempts**. The original 396 include 120 development turns, 36 Realtime turns and 240 held-out turns. Four follow-ups added 144 turns. There were 10 deliberate interruptions and 160 phone trials. The setup probes, clean-install pair, calibration and interface checks have separate records.

The [second pass](results/audit.json) rescanned 700 stereo files. I reviewed 79 pairs of waveform markers, including all 6 within 30 ms of the target. Changing the energy threshold on the return track moved onset by 33 ms at p95. Two ranges crossed 500 ms. G089 fails with either marker. Q027 is the only nominal pass that could change. It affects the second F test only. The two caller-track mismatches, T372 and X022, already failed clock checks.

After the trials, I added a timestamp when the worker first submits voiced audio to LiveKit’s audio source and the source accepts it. This helps narrow down a silent return such as G075. It cannot recover the missing timestamp for earlier trials or tell us exactly when a network packet left the process.

For the [two interface checks](results/live-check.json), I chose the same recorded question, `extra-01`, with setting G. Each worker produced a complete spoken reply. I downloaded the stereo WAV and checked its first sound against the time displayed by the app. The browser never requested microphone access.

| Worker | Submission after final decision | Already queued | Source wait | Caller gap |
| --- | ---: | ---: | ---: | ---: |
| LiveKit | 5.01 ms | 0.00 ms | 0.81 ms | 518 ms |
| Pipecat | 177.08 ms | 0.00 ms | 0.64 ms | 733 ms |

Each row is one diagnostic call. The first three intervals come from the worker. The last uses the caller’s own recording. Their time origins differ. Compare the [LiveKit screen](results/interface/livekit.png) with [its WAV](results/interface/livekit.wav) and the [Pipecat screen](results/interface/pipecat.png) with [its WAV](results/interface/pipecat.wav). An earlier LiveKit check displayed 413 ms. The test expected a lowercase label and stopped before downloading the audio, so it could not independently verify that reading. The check now ignores capitalization.

All 81 distinct automated tests passed. I ran 76 independent tests with five workers. The five tests requiring media services ran separately with the local room server, Chromium and SIP bridge. The offline player loaded all 76 embedded examples without a network request.

## Usage and spending

Across 674 three-stage attempts the logs show 99.69 minutes of recognizer audio, 28,567 characters submitted for speech, and 107,069 input plus 6,758 output tokens reported by the model. The observed usage adds up to **$1.96** at the illustrative rates below. Some canceled work may be missing.

| Service | Estimated three-stage usage | Reserved across all runs | Strict project limit |
| --- | ---: | ---: | ---: |
| Deepgram | $0.768 | $14.28 | < $30.00 |
| ElevenLabs | $1.143 | $29.52 | < $30.00 |
| OpenAI | $0.054 | $23.91 | < $50.00 |

On the held-out set the estimate per valid answer, including the cost of failed attempts, was $0.0035 for LiveKit and $0.0033 for Pipecat. The [group table](results/groups.csv) gives the corresponding estimates by worker, setting and route.

The calculation in [export.py](bench/export.py) uses $0.0077 per minute for [Deepgram](https://deepgram.com/pricing), $0.04 per 1,000 characters for [ElevenLabs](https://elevenlabs.io/pricing/api) and $0.40 / $1.60 per million input / output tokens for [GPT-4.1 mini](https://developers.openai.com/api/docs/pricing). Account-specific discounts, subscription credits, retries and minimum billing increments can change the bill.

The [reservation totals](results/reservations.json) cover the full study, setup probes, repeat runs, live interface checks and narration. Each paid operation reserves a conservative amount before starting. The ledger retains unused amounts. Direct Realtime used a separate allowance. Its traces lack complete audio-token usage, so the three-stage estimate excludes it. There was no number rental, hosted room or carrier charge. The provider invoices were outside this test.

## Which version I would pilot

**For mixed questions, start with LiveKit B2.** Keep prediction at 0.40 and final confidence at 0.70. This decision rests on the zero early replies and the ability to prepare speech for the narrow follow-up. The paired interval leaves open whether either framework is faster in general. If callers regularly interrupt, Pipecat's behavior in the interruption test is a reason to choose it or to revisit how LiveKit stops playback.

**For read-only hours, compare G with B2 on real callers.** LiveKit G reached a valid median below 500 ms on two separate sets dominated by long, predictable questions. It still interrupted a caller and only half of its fresh attempts met the strict goal. I would keep it experimental. Before any deployment, give the model an explicit list of allowed facts, reject unsupported schedule details and require an actual booking result before confirming a reservation.

**Next speed experiment.** Hold the voice, caller recordings and end conditions fixed. Change the worker location and the model endpoint one at a time. Measure first visible text, canceled work, caller-side latency and incorrect answers together. Faster text would also benefit short replies where there is little time to predict. Repeat the best configuration with spontaneous speech and an acoustic recording through a real carrier.

## Engineering lessons

**Where a worker starts matters.** The first clean interpreter launches took 4,999 ms for LiveKit and 3,188 ms for Pipecat. Two more fresh launches with local caches available took 812–831 ms and 493–511 ms respectively. These [six measurements](results/cold.json) cover imports and worker initialization, before any provider session. They ran at lower scheduling priority while the main study was active. Keep workers loaded. The separate `ready_ms` field starts after a worker boots and ends at its framework's ready callback. LiveKit and Pipecat signal readiness at different stages of connection setup.

**Clean installation.** With package caches, Chromium and the media server already on the Mac, the clean setup took about six seconds from log creation to completion. The same fresh source tree with the original worker and lockfile hashes reproduced the first scheduled pair. Both heard “Yes” and confirmed the offered slot. [The rerun](results/clean.json) took 1,977 ms on Pipecat and 5,076 ms on LiveKit. On the latter call 3,581 ms elapsed between the worker's last loud input and recognition finalization. These two checks were excluded from the study.

**The hardest LiveKit issue was timing the turn.** A second wait after speech recognition could consume the entire target. Selecting STT-controlled turns and removing the fixed minimum let the baseline begin its model request within a few milliseconds of the final signal. A model request could also be canceled and replaced. T038 has three requests for one caller question. The timing breakdown follows the request that produced the first spoken answer, so an abandoned draft cannot inflate that model duration.

**The hardest Pipecat issue was observing when speculation becomes audible.** I batched recognizer input into the same 40 ms payloads as LiveKit and deduplicated the frames observed at multiple processors. During speculative generation Pipecat can withhold text until confirmation. The main comparison reports the first text visible at the pipeline boundary. The follow-up adds a separate pre-release token timestamp. Cancellations are counted from LiveKit task cancellation or Pipecat cancellation frames. These are different events, and a canceled operation may still incur a provider charge.

**A speaking indicator is insufficient.** In early browser tests a subscribed remote track was silent until it had a playing media element. The client attaches that element at zero volume and routes sound through the worklet once. It starts recording on the first scheduled render block. The primary metric comes from the two recorded channels. A server's speaking state and a received packet alone cannot establish listener playout.

**Failure containment.** Local checks exercised room separation, disconnect and rejoin, stale stop requests, a failed startup followed by a fresh session, a synthetic microphone track, stereo download and mid-stream SIP hangup. The controller times out sessions, closes old workers and gives a new call its own room. It does not restore a conversation after a dropped external provider connection.

The original worker adapters contained 205 lines for [LiveKit](results/revisions/workers/livekit/agent.py.txt) including its Realtime control and 170 for [Pipecat](results/revisions/workers/pipecat/agent.py.txt). That includes blank lines and instrumentation. The current [LiveKit](workers/livekit/agent.py) and [Pipecat](workers/pipecat/agent.py) workers include the extra experiments. Some instrumentation wraps internal adapter methods, so repeat the integration checks on any SDK upgrade.

## Limits and reproducibility

Synthetic English questions improve repeatability. They do not establish accuracy for spontaneous human speech, a noisy call center, other languages or concurrent callers. The Mac hosted the media server and both workers. Only Deepgram's selected endpoint gives an explicit provider region. The other processing locations are unknown. There was no hosted deployment, Twilio call, public telephone network, external recorder or handset in this evaluation.

The [README](README.md) explains replay, a new live call and offline rescoring. Request-level diagnostics are in [generations.csv](results/generations.csv) and caller-level observations are in [attempts.csv](results/attempts.csv). The original screening manifest predates automatic caller-code hashing. The later manifests record that hash. An early recorder revision is preserved alongside the original workers. The screen decision is unchanged. The exported diagnostics match events to the generation that actually spoke, and the separate unsupported-claim flag also checks recurring phrases such as “every morning.” Neither diagnostic changes the definition of a passing turn.
