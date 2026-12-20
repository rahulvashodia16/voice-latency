# Half Second

## On-device follow-up

The [new experiments](results/on-device/README.md) move all three models to the same Mac and remove the office-hours shortcut from live calls. With the original 2B model and adaptive balanced pauses, both frameworks started all eight replies in time on a development call. Ten of those 16 replies also passed the content review. The same questions over a local SIP bridge produced 13 timely starts and seven useful replies in time. The [on-device results](results/on-device/README.md) also cover public audio, two fine-tunes, a larger model and the effect of caller hesitations.

Watch the [narrated follow-up](results/Walkthrough.mp4), compare the [on-device phone calls](results/Local-Calls.mp4) or inspect the [timing method](results/on-device/Methods.md). The original provider study below keeps its own settings, validity criteria and results.

## Original provider study

**Can a caller hear a useful answer in under 500 milliseconds?** Both three-stage agents missed the target on the fixed test. LiveKit answered in a median **1,871 ms** and Pipecat in **1,928 ms** when replies were valid. That is 1,371 and 1,428 ms over the goal. The language-model wait alone was typically longer than half a second.

**Where half a second was possible.** Longer office-hours questions let the model prepare a fresh reply while the caller was still speaking. Playback waited for the final transcript. On 12 new questions including corrections and unrelated requests, LiveKit achieved a **422 ms** valid median, with **6/12** correct and under 500. Pipecat reached **700 ms** and **3/12**. Both cut in once. All nine fast answers involved office hours.

**What improved on mixed questions.** The later general draft cut the median wait for valid answers to **1,483 ms on LiveKit** and **1,571.5 ms on Pipecat**. The same 24 questions ran once per framework. The rerun had 43 valid replies, one early reply and zero qualifying replies under 500 ms. The first-text delay inside the two frameworks stayed near 800–900 ms. [See the model comparison and failure cases](#faster-replies-on-mixed-questions).

**What I would use.** For a pilot I would keep the compact prompt, require a confirmed turn before speaking and measure interruptions. LiveKit B2 avoided speaking over anyone in the larger fixed test. Pipecat stopped its own speech sooner when interrupted. The framework ranking remains uncertain.

**What happened on a call.** Across 72 calls, high eagerness gave inconsistent gains over low. On longer questions both agents beat 500 ms on three of twelve calls with the original G fast path. With a shorter prompt and priority processing, LiveKit passed four and Pipecat passed one. A separate AI caller held three exchanges with each agent. [Watch both calls](results/AI-Calls.mp4). The local bridge used real SIP signaling and telephone audio. Carrier and handset latency remain unmeasured.

[Original demo](results/Demo.mp4) · [Presentation](results/Findings.pdf) · [Interactive recordings](results/Listen.html) · [Reproduction steps](README.md)

[Method](#what-ran) · [Eagerness](#eagerness-and-time-to-first-audio) · [Fresh questions](#repeat-on-12-fresh-questions) · [Phone paths](#telephony-without-a-phone-number) · [SIP tests](#what-changed-on-sip) · [AI conversations](#two-conversations-driven-by-voice) · [Engineering notes](#engineering-lessons)

**[Live demo retest](#live-demo-retest).** Both agents handled eight conversational turns, including an interruption and a correction. The median wait was 1,572 ms on LiveKit and 1,284 ms on Pipecat. None of the sixteen replies started within half a second.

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

## Faster replies on mixed questions

I tested three ways to shorten the wait. Ask for a shorter answer, start the language model sooner, and request priority processing. The first test measured the model in isolation. The next measured everything the caller heard.

### When the first text arrived

I sent the same 12 development prompts to six configurations over a warm connection. I used the same history for each version of a question and rotated their order. I timed the first nonempty text delta. The [full table](results/model-race.csv) and [raw streams summary](results/model-race_samples.jsonl) retain failed requests. A clean reply passed both the existing content rule and the separate check for unsupported claims.

| Model | Prompt and processing | First text p50 | p95 | Clean |
| --- | --- | ---: | ---: | ---: |
| GPT-4.1 mini | Original, automatic | 696.5 | 866.7 | 7/12 |
| GPT-4.1 mini | Seven words, automatic | 792 | 973.3 | 12/12 |
| GPT-4.1 mini | Seven words, priority | **540** | 731.8 | **12/12** |
| GPT-5.4 nano | Seven words, automatic | 610 | 869.5 | 11/12 |
| GPT-5.4 mini | Seven words, automatic | 764.5 | 947.9 | 10/12 |
| GPT-4.1 nano | Seven words, automatic | No text | — | 0/12 |

GPT-4.1 nano returned HTTP 404 on all twelve requests in this environment. The five-word prompt with digits was a separate [12-question check](results/model-compact_samples.jsonl). It produced 198 response characters versus 340 for the seven-word priority prompt and passed all 12 checks. Its median time to first text was 667.5 ms.

I repeated the comparison with [three configurations](results/model-paired.csv) on the 24 original test questions. Within each group of three I changed only the prompt or the requested processing tier. Each configuration held each position eight times. Every priority stream reported the requested tier.

| GPT-4.1 mini | First text p50 | First text p95 | Whole response p50 | Clean | Characters |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original prompt, automatic | 655 | 773 | 756.5 | 13/24 | 1,041 |
| Five words, automatic | 656 | 994 | 819.5 | 24/24 | 404 |
| Five words, priority | 618 | 746.4 | 683.5 | 24/24 | 404 |

The [paired requests](results/model-paired_samples.jsonl) show why I would measure again before paying for priority in production. It beat automatic processing for 17 of the 24 identical five-word prompts. The median within-question saving was 105.5 ms, down from 259.5 ms across 12 development pairs with the seven-word prompt. The difference between the two group medians was 38 ms. Those numbers answer different questions. A faster text stream can still arrive too late to meet the 500 ms goal.

### What the caller heard

The [general draft](workers/quick.py) can begin on any topic when speech recognition returns a sentence ending. It permits two private starts per turn and discards changed text. Only the provider’s final transcript can authorize playback. LiveKit can prepare audio early. Pipecat can hold text until the final decision. Both use a 0.70 final threshold, priority processing and the shorter five-word prompt for the replay, called H5. Neither worker reads the benchmark labels or uses cached answers.

| Worker and run | Valid | First audio p50 | Valid p50 | Valid p95 | First exposed text p50 | Early | Under 500 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| LiveKit B2, original | 110/120 | 1,854 | 1,871 | 2,704 | 807 | 0 | 0 |
| LiveKit H5, replay | 21/24 | 1,492 | 1,483 | 2,146 | 832 | 1 | 0 |
| Pipecat B1, original | 107/120 | 1,924 | 1,928 | 2,805 | 895 | 3 | 0 |
| Pipecat H5, replay | 22/24 | 1,571.5 | 1,571.5 | 2,445.5 | 852 | 0 | 0 |

For each question I compared the new valid reply with the median of that question’s earlier valid replies. LiveKit was faster on 16 of 20 comparable questions, with a median saving of 242 ms. Pipecat was faster on 19 of 22, saving 389 ms. The [pair table](results/comparisons.json) also includes first speech across all 24 questions. The runs took place at different times. This was a replay of known questions with several settings changed together, so it cannot isolate the effect of priority processing.

A shorter answer and more overlap helped the caller even when first text was slow. LiveKit's median request started 208 ms before the final decision, compared with 104 ms in the original run. Pipecat's started 177 ms before, compared with 39 ms. Pipecat observed its first text internally after 801 ms and released it after 852 ms at the median. The two clocks measure different stages. There were 75 model starts in 48 calls, and 23 draft rejections. All 55 streams that supplied tier metadata reported priority. No H5 reply triggered the extra-claim rule.

**Why the mixed replay still missed 500 ms.** On all 43 valid H5 browser turns the model took at least 500 ms from request to first text internally. Just six had any text ready when the recognizer confirmed the turn. On 25, the first text arrived at least 500 ms *after* confirmation. Starting a draft early helped only if enough of the request overlapped the caller’s speech. To reproduce this timing, filter [attempts.csv](results/attempts.csv) to valid rows in `mixed` and add `request_vs_end_ms` to `first_text_before_gate_ms` for each row. A negative sum means the first text arrived before confirmation.

Three failures illustrate the remaining risk.

* On H007 and H008 the caller changed Monday to Thursday. LiveKit began 1,007 ms too early. Pipecat produced multiple replies.
* On H033 and H034 both recognizers first heard “That works.” The final transcript was “That what?” Both agents asked for clarification and failed the original acceptance task.
* H035 waited 9,244 ms for text. Audio began 9,847 ms after the caller stopped and the return was interrupted. This attempt stays in the denominator. A valid-only p95 misses that experience.

## What changed on SIP

### Eagerness on telephone audio

I used OpenAI Realtime through LiveKit to change semantic eagerness directly. The three-stage agents use Deepgram thresholds instead. The [SIP schedule](results/manifests/sip_eagerness.json) covers the same 12 development recordings twice per setting over four blocks. Within each matched set the caller sent identical audio at low, medium and high eagerness. Each level occupied each position eight times. The server acknowledged the requested level on all 72 calls. The bridge authenticated and closed all 72 and received 29,605 packets with no missing sequence numbers.

| Eagerness | First audio p50 | First audio p95 | Valid p50 | Valid | Valid without extra-claim flag | Under 500 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Low | 1,941 | 2,603.1 | 1,942 | 23/24 | 20/24 | 0 |
| Medium | 1,915 | 2,708.7 | 1,915 | 24/24 | 24/24 | 0 |
| High | 1,970 | 2,468 | 1,950 | 23/24 | 19/24 | 0 |

**The effect changed direction.** On all 24 matched first-audio pairs, high minus low had a median of −62.5 ms. The four block medians were +80, −363, +33.5 and +174.5 ms. Resampling whole blocks gave a descriptive 95% range of −231 to +174.5 ms. On the 23 jointly valid pairs, the median difference was −71 ms. High minus medium was −29.5 ms for first audio and low minus medium was +4.5 ms. The small sample gives no dependable speed ranking. I would keep medium as the default here and test longer pauses before changing it.

In **Eagerness on SIP** in [Listen.html](results/Listen.html), compare R001, R002 and R003. The same vague question got a response after 2,221 ms at low, 2,011 ms at high and 1,567 ms at medium. Even a passing transcript can be risky. R037 promised to hold a slot without a booking tool. The simple extra-claim filter missed it.

### Fast and general replies on SIP

The [G phone replay](results/manifests/sip_fast.json) used the same 12 longer recordings in the same order as browser validation. [G5](results/manifests/sip_priority.json) repeated the SIP test with the same pause rule, a shorter prompt asking for digits and punctuation, and priority processing. The [H5 phone check](results/manifests/sip_mixed.json) used the first numbered question in each of the six mixed categories. Times are in milliseconds.

| Worker | Route and setting | Valid | Valid p50 | Valid p95 | Under 500 |
| --- | --- | ---: | ---: | ---: | ---: |
| LiveKit | WebRTC G | 11/12 | 422 | 1,540 | 6/12 |
| LiveKit | SIP G | 10/12 | 704.5 | 1,613 | 3/12 |
| LiveKit | SIP G5 | 10/12 | 631.5 | 1,726.7 | 4/12 |
| Pipecat | WebRTC G | 10/12 | 700 | 1,955 | 3/12 |
| Pipecat | SIP G | 10/12 | 550.5 | 1,997 | 3/12 |
| Pipecat | SIP G5 | 10/12 | 900.5 | 2,525.4 | 1/12 |
| LiveKit | SIP H5 | 6/6 | 1,410.5 | 2,175 | 0/6 |
| Pipecat | SIP H5 | 6/6 | 1,857.5 | 2,162 | 0/6 |

G returned the correct closing time in 333 ms on S005 and 537 ms on S006. All six passing SIP G results stayed below the threshold when the detector settings varied. On S007 and S008 the recognizer split “today” into a separate turn and both agents asked which day. On S021 and S022 both answered the first half of a correction, starting 1,494 and 1,047 ms early. A locally complete sentence can still be followed by a correction.

**Did G5 help?** LiveKit’s fastest valid response was [138 ms on K024](results/audio/K024.wav). Its median time to first audio across all attempts was 533 ms. Pipecat’s was 900.5 ms. All five qualifying G5 replies stayed below 500 ms when the detector threshold varied. Both agents again struggled when the recognizer split off “today” (K007 and K008). Both interrupted a correction (K021 and K022).

**When fast answers happened.** In the SIP G test, five of six passing replies had text ready before turn confirmation. In G5, all five did. This pattern depended on the question. The 12 valid H5 phone replies covered a broader range of questions. None had text ready at confirmation.

Compare G5 with G on the ten questions where both modes gave valid replies for each worker. LiveKit sped up on four, with a median change of +6.5 ms across all ten. Pipecat sped up on three, with a median change of +63.5 ms. A few large gains can move a group median even when most individual questions get slower. The [matched results](results/comparisons.json) give little reason to pay for priority on this path. The prompt also changed, so this test cannot isolate the tier effect.

On the ten jointly valid G prompts per worker, the median SIP gap relative to WebRTC was +60.5 ms on LiveKit and −164 ms on Pipecat. On the six matched H5 questions the differences were −89.5 and +151.5 ms. The runs used different sessions with variable cloud latency. A mobile carrier would introduce an additional, unmeasured path.

## Two conversations driven by voice

[Watch both continuous calls](results/AI-Calls.mp4) or choose **AI caller on SIP** under **Recordings** in [Listen.html](results/Listen.html). A separate GPT Realtime caller played a patient looking for an appointment. I told it to open by asking when it could be seen, then to ask two short follow-ups based on what it heard. Its only feedback from the desk was 8 kHz telephone audio. The caller had no access to the desk’s prompt, event logs, expected answers or transcripts. The receptionist used the seven-word general draft, H. The gaps below are in milliseconds.

| Recording | Duration | First gap | Second gap | Third gap |
| --- | ---: | ---: | ---: | ---: |
| [LiveKit](results/audio/dialogue/livekit.wav) | 25.0 s | 1,450 | 1,383 | 1,201 |
| [Pipecat](results/audio/dialogue/pipecat.wav) | 24.1 s | 1,984 | 1,110 | 1,264 |

Each agent asked which day the caller preferred. The caller tried Friday morning with LiveKit and Monday afternoon with Pipecat. Both offered Thursday at three. The caller then asked if that was the earliest appointment. The two final questions refer to a time the caller learned over the phone.

The [caller code](bench/dialogue.py) buffers one synthetic question at a time and sends it in 20 ms packets. It waits for 700 ms of return silence before generating a follow-up. That pause and the caller’s generation time appear in the recordings and fall outside each receptionist response gap. Each call kept one SIP dialog and one continuous audio timeline. The [LiveKit](results/audio/dialogue/livekit.json) and [Pipecat](results/audio/dialogue/pipecat.json) records include hashes of the audio sent to the model, which the offline export checks against the recorded agent track.

I kept two earlier caller pilots separate. The smaller caller model briefly played the wrong role on one. The other reached its 25-second deadline during the last reply. The revised caller has an explicit patient role and closes its model connection after generating its final question so the desk can finish. The calls demonstrate conversation and transport. They cannot measure how a human speaker would interrupt or hesitate.

## Live demo retest

I sent the same eight questions through the browser microphone input in two continuous WebRTC calls. A synthetic caller (macOS Samantha, 171 words per minute) followed a script. Each agent heard the audio, used the conversation so far and generated a fresh reply. The only background I entered was that a weekend workshop started at 7:30 pm and cost 900 Indian rupees per person.

| What the caller tried | [LiveKit](results/live-demo/livekit.flac) | [Pipecat](results/live-demo/pipecat.flac) |
| --- | ---: | ---: |
| Ask which country Kyoto is in | 1,738 ms | 1,558 ms |
| Ask about currency without naming the city again | 1,239 ms | 1,277 ms |
| Ask for the workshop time and price | 1,111 ms | 2,645 ms |
| Ask to book a seat | 1,565 ms | 1,291 ms |
| Switch to Rome and ask about currency | 1,909 ms | 1,180 ms |
| Ask how rainbows form | 2,175 ms | 2,200 ms |
| Interrupt with twelve times eight | 1,579 ms | 1,117 ms |
| Ask for the latest destination | 1,157 ms | 1,019 ms |
| **Median wait** | **1,572 ms** | **1,284 ms** |

Both agents gave the time and price, declined to promise a booking, switched from yen to euros, answered ninety-six after the interruption and remembered Rome. The caller interrupted the explanation on purpose. Some of the explanation remained audible for about 0.7 seconds on LiveKit and 1.0 second on Pipecat after the caller started talking. One call per framework shows that the features worked on this replay. It cannot establish a speed ranking or predict performance for a human caller.

**What changed.** The live agent uses Deepgram Flux, GPT-5.4 nano and ElevenLabs Flash. The study's fixed schedule, answer-length limits and office-hours rule stay in benchmark mode. In live mode the model can draft an answer on an early turn signal or a question mark. If the words change, that draft can be discarded. The agent waits for confirmation to release audio. A complete sentence can go to synthesis after 160 ms without more text even if the model stream is still open. An earlier rehearsal had an eight-second wait despite first text appearing in roughly one second. A delayed final event can now be handled, though a slow first token still delays speech.

**Why the turn settings changed.** I held the early threshold at 0.40 and replayed the same audio at three final thresholds. At 0.60, the recognizer ended the workshop question before the price request. At 0.75 and 0.85, it kept both parts together. I chose 0.75. In the full retest LiveKit still saw two final fragments, yet the recording contains a single audible answer covering both facts. Pipecat heard one question. Turn detection can still split a pause.

**Why the calls stayed open.** The 68-second recordings exceeded the former 35-second cutoff. Each session started ten model requests including drafts. LiveKit sent 789 speech characters and Pipecat sent 724, beyond the old 240-character limit. An [earlier LiveKit rehearsal](results/live-demo/pause.flac) ran 134 seconds, including a deliberate 69-second pause. Skip to 1:49 to hear the caller return and correct a name. That rehearsal used the earlier 0.60 final threshold and is excluded from the table.

**Spending and failure handling.** The browser checks available ElevenLabs credit when the key permits it. It blocks a known empty balance without overage access and warns about low or unknown credit. A quota failure during a call shows a reason, releases the microphone and makes the captured audio available. Tests simulated these failure paths without emptying a real account. Two minutes of silence or twenty seconds without contact from the browser can close an abandoned call. The historical research ledger stays separate.

**How to check the measurements.** The [turn records](results/live-demo/calls.json) include the prompts, reply text, playback positions and audio hashes. The [offline test](tests/test_results.py) rereads both 48 kHz channels with `speech_regions`. It uses floors of 0.0018 for the caller and 0.003 for the agent, groups caller pauses shorter than one second, then measures from the end of each question to the next reply onset. During the interruption, the previous reply already in progress cannot count as the new reply. The recording measures browser audio and excludes acoustic and carrier delay. These calls are separate from the scored study.

## Checks on the evidence

The [trial table](results/attempts.csv) keeps all **890 scheduled attempts**. The original 710 cover 120 development turns, 36 Realtime turns, 240 held-out turns, 144 optimization turns, 10 deliberate interruptions and 160 phone trials. The next 180 cover 48 mixed browser turns and 132 SIP calls. The latter include 72 eagerness tests, 24 G, 24 G5 and 12 H5 trials. All 172 fixed-input SIP calls authenticated, closed cleanly and showed zero missing return packet sequence numbers. The AI conversations, model comparisons, setup probes, clean-install pair, calibration and interface checks have separate records.

The [second pass](results/audit.json) rescanned 880 stereo recordings. Ten failed attempts had no WAV. The [waveform review](results/Review.html) shows 102 pairs of markers, including all eight within 30 ms of the target. Changing the energy threshold on the return track moved onset by 26.15 ms at p95. Two ranges crossed 500 ms. G089 fails with either marker. Q027 is the only nominal pass that could change. It affects the second F test only. The two caller-track mismatches, T372 and X022, already failed clock checks.

After the trials, I added a timestamp when the worker first submits voiced audio to LiveKit’s audio source and the source accepts it. This helps narrow down a silent return such as G075. It cannot recover the missing timestamp for earlier trials or tell us exactly when a network packet left the process.

For the [two interface checks](results/live-check.json), I chose the same recorded question, `extra-01`, with setting G. Each worker produced a complete spoken reply. I downloaded the stereo WAV and checked its first sound against the time displayed by the app. The browser never requested microphone access.

| Worker | Submission after final decision | Already queued | Source wait | Caller gap |
| --- | ---: | ---: | ---: | ---: |
| LiveKit | 5.01 ms | 0.00 ms | 0.81 ms | 518 ms |
| Pipecat | 177.08 ms | 0.00 ms | 0.64 ms | 733 ms |

Each row is one diagnostic call. The first three intervals come from the worker. The last uses the caller’s own recording. Their time origins differ. Compare the [LiveKit screen](results/interface/livekit.png) with [its WAV](results/interface/livekit.wav) and the [Pipecat screen](results/interface/pipecat.png) with [its WAV](results/interface/pipecat.wav). An earlier LiveKit check displayed 413 ms. The test expected a lowercase label and stopped before downloading the audio, so it could not independently verify that reading. The check now ignores capitalization.

All 91 distinct automated tests passed. I ran 86 independent tests with ten workers. The other five required the local room server, Chromium or the SIP bridge and ran serially. The offline player loaded all 106 embedded trial previews and both continuous AI conversations without a network request. The decoded video audio matched the source recordings with a correlation above 0.999 for each call.

## Usage and spending

The original 710 attempts included 674 three-stage trials and 36 direct Realtime trials. The 674 three-stage records show 99.69 minutes of recognizer audio, 28,567 characters submitted for speech and 107,069 input plus 6,758 output tokens reported by the model. This portion alone adds up to **$1.96** at the illustrative rates below. Some canceled work may be missing. The estimate excludes Realtime, the later experiments and the conversations.

| Service | Estimate for original 674 trials | Reserved across all runs | Strict project limit |
| --- | ---: | ---: | ---: |
| Deepgram | $0.768 | $16.52 | < $30.00 |
| ElevenLabs | $1.143 | $29.97 | < $30.00 |
| OpenAI | $0.054 | $48.27 | < $50.00 |

On the held-out set the estimate per valid answer, including the cost of failed attempts, was $0.0035 for LiveKit and $0.0033 for Pipecat. The [group table](results/groups.csv) gives the corresponding estimates by worker, setting and route.

The calculation in [export.py](bench/export.py) uses $0.0077 per minute for [Deepgram](https://deepgram.com/pricing), $0.04 per 1,000 characters for [ElevenLabs](https://elevenlabs.io/pricing/api) and $0.40 / $1.60 per million input / output tokens for [GPT-4.1 mini](https://developers.openai.com/api/docs/pricing). Account-specific discounts, subscription credits, retries and minimum billing increments can change the bill.

The [reservation ledger](results/reservations.json) includes 1,162 entries covering the full study, pilots, canceled work, both sides of the AI calls, interface checks and narration. It retains unused allowances. The later speech meter counted 2,668 characters in prepaid blocks of 60, leaving room for 152 more characters under the local limit. The export omits cost estimates for priority requests and direct Realtime. Provider invoices were unavailable. No phone number, hosted room or carrier subscription was required.

## Which version I would pilot

**For mixed questions, compare the compact draft with LiveKit B2.** B2 had no early replies in 120 held-out turns at a prediction threshold of 0.40 and final confidence of 0.70. Keep that setting as a fallback. Run H5 silently on the same calls first and check corrections, unsupported facts and discarded drafts. H5 saved time on most comparable questions but interrupted a correction. If callers regularly interrupt, Pipecat’s faster stop in the interruption test is a reason to consider it. For direct Realtime over SIP, keep semantic eagerness at medium pending a larger trial.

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
