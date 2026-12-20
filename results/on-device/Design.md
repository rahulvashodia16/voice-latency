# Can a voice agent answer a new question in half a second?

> **Earlier research and baseline.** This report predates the [fine-tuning test](../../bench/adapter/README.md), the revised pause detector and the local SIP experiments. The [new measurements](README.md) cover those changes.

**This M4 Mac started some newly generated replies within 500 ms, but missed the target often.** In two development calls, 15 of 16 replies started in time. When both agents faced the same 31 public recordings, LiveKit met the target 15 times and Pipecat 19 times. An AI-assisted review found just **4 of 31 replies per framework** both useful and on time. [Development calls](development/measurements.json) [Caller measurements](measurements.json)

In these tests, both LiveKit Agents and Pipecat ran recognition, language generation and speech synthesis on the Mac. They began preparing an answer during a pause and held the audio until the system judged the caller had finished. The remaining choices concern how much speech to wait for, how to recognize a correction and how to keep a small model from making up an answer. [LiveKit turn tuning](https://docs.livekit.io/agents/logic/turns/tuning/) [Voice-Light](https://arxiv.org/pdf/2609.20995)

## The 500 ms test

Imagine asking how many grams are in a pound. Mark the instant the last consonant of *pound* ends. On the same clock, mark the first audible speech in the new reply that comes back to the caller. Subtract the two readings. A qualifying start needs a gap of at least zero and strictly less than 500 milliseconds. A reply at 500 counts as late. A negative result means overlap. Judge usefulness separately. A quick promise to do something the agent cannot do fails that test.

A **single stereo recording** is a simple way to get both readings on one clock. Capture the caller on the left and the return audio on the right. In the browser trial, both travel through the actual WebRTC room. The test driver substitutes a recorded microphone stream. It never sends the transcript or the expected answer to the worker. The speech gap includes the incoming audio path, the turn decision and any unfinished inference. It also includes audio generation and the return path up to the browser's audio graph. Measuring the additional delay from the browser to the listener would require a controlled loopback through the actual devices. Browser audio timestamps help relate rendering to the output device. [Web Audio clock](https://developer.mozilla.org/en-US/docs/Web/API/AudioContext/getOutputTimestamp) [Development calls](development/measurements.json)

A server can report a fast number at several earlier points. A language model might emit its first token. A voice engine might return a block containing silence. An agent might put audio into a queue that has yet to drain. None of these events tells us when someone could start listening. In the Voice-Light study, the median from the final voice detector event to first server audio was 758 ms across 36 turns. The median to browser rendering was 836 ms across 13 fully traced turns. Different samples make subtraction misleading. The measured median from sending audio to rendering was 95 ms on the traced sample. The researchers also started timing at an internal decision, after some of a caller's wait could already have elapsed. [Voice-Light](https://arxiv.org/pdf/2609.20995)

A second trap is omitting generation. John Robinson's October 2026 MacBook experiment reached 347 ms by speaking the recognized words back. In the version that generated a response, the first spoken word took about 600 to 800 ms. Only the second test includes the work of composing an answer. The processor, model and recording conditions differ from those in the M4 test. [Mac voice agent prototype](https://www.storminthecastle.com/posts/mac_voice/)

### Count every attempt

| Observation at the caller | Timing result | Quality review |
| --- | --- | --- |
| New speech begins after 420 ms | In range | Check what it actually says |
| A wrong answer starts after 220 ms | In range | Fail |
| A spoken acknowledgment buys time | Record its onset separately | Locate the first useful words before crediting the answer |
| The agent starts while the caller is still asking | Early | Check for a split or stale transcript |
| No response or an unreliable recording | Missing or uncertain | Retain the attempt in the denominator |

Show the median, the 95th percentile, the number of early replies and the fraction of all attempts inside the window. Report separately how many replies met the content test. In the independent LiveKit run, the median was 493 ms. One early reply counted as a negative gap. Of 31 attempts, 15 started in range and 15 were late. [Caller measurements](measurements.json)

In Full-Duplex-Bench, Moshi averaged 265 ms for conversational turns it took. It took the turn in 94.1% of the smooth transition examples and also in 98% of the examples where a speaker paused inside an unfinished turn. In the latter case, the agent risks interrupting a caller who is thinking of the next word. Test both kinds of silence. [Full-Duplex-Bench](https://arxiv.org/pdf/2503.04721)

## Generating the first spoken words

A detector that needs 300 ms of quiet leaves less than 200 ms for unfinished work, including audio delivery. The agent can use those 300 ms to decode speech and start a tentative reply. LiveKit supports preemptive language generation and synthesis. Pipecat's eager turn mechanism lets a provisional turn be canceled or confirmed. In both cases the agent needs an explicit rule about when a private answer may be heard. [LiveKit turn tuning](https://docs.livekit.io/agents/logic/turns/tuning/) [Caller measurements](measurements.json)

### What each component does

**Listen.** The workers send 16 kHz mono audio to the same local recognizer. Silero estimates when speech is present. The code keeps a short buffer of preceding sound so the start of the first word survives the decision. Parakeet TDT decodes the audio available at a candidate pause. Although callers stream audio continuously, this particular decoder works on segments. It can revisit a longer segment if the utterance continues. [Parakeet transducer](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/nemo-transducer-models.html) [Caller measurements](measurements.json)

The starting implementation examined 32 ms blocks and their shorter energy windows. A candidate pause could produce a draft after roughly 32 ms of quiet. Its decoder received 128 ms of zero padding to help resolve the last speech sounds. Padding cannot advance the silence clock. The decision to release speech uses only audio time actually received. High, medium and low eagerness required 176, 248 and 640 ms of quiet respectively. At low eagerness, the pause alone exceeds the target. The caller recording reveals the actual wait. [Caller measurements](measurements.json)

Acoustic context matters even when a model is fast. A published streaming recognition example uses 160 ms chunks. At its reported throughput the computation takes around 56 ms per chunk on the test system. An implementation waiting for a whole chunk might spend about 216 ms accumulating and decoding it. Some of that work can occur during speech. In another example, an endpoint rule in a Sherpa demonstration waits 1.2 seconds after speech. Substituting a smaller decoder while keeping that final rule would leave the entire half-second target out of reach. Neither figure describes the actual Mac implementation. [Streaming ASR study](https://arxiv.org/abs/2604.14493) [Zipformer documentation](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-transducer/zipformer-transducer-models.html)

**Prepare an answer.** The local server runs a quantized Qwen3.5 2B model. It starts a fresh context for each call and warms the general instructions with an empty user message. It discards that output. A caller can provide short background notes. The model gets no test labels, expected questions, caller file names or timings. It can use earlier turns to remember a corrected destination without any hardcoded answers. [Qwen model card](https://huggingface.co/Qwen/Qwen3.5-2B/raw/main/README.md) [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/b12774/tools/server/README.md) [Caller measurements](measurements.json)

While a pause is still tentative, the language model can produce text. LiveKit receives a provisional transcript and reconciles it with the final transcript through its agent session. Pipecat can cancel an eager turn when speech resumes. The local Pipecat voice service also prepares a first phrase privately and checks that its text still matches before reuse. A changed request must supersede the old one. Playing a draft, appending it to permanent conversation history or acting on it too early would all turn speculation into a user-visible error. [LiveKit turn tuning](https://docs.livekit.io/agents/logic/turns/tuning/) [Voice-Light](https://arxiv.org/pdf/2609.20995) [Caller measurements](measurements.json)

Suppose a caller changes the delivery location from the front desk to the loading bay. If the caller resumes speaking during the pause, discard the first draft. If the agent has begun speaking, stop playback and let the correction take precedence. If an outside action were ever connected, it would need a separate confirmation step. The current demo has no such action capability. A claim that it sent a message must fail a review even if that claim arrives in 150 ms.

**Speak a phrase.** Phonon produces audio in frames representing 80 ms of speech. Frame duration alone says little about how quickly the caller hears the first voiced sample. The initial implementation sends an early phrase at punctuation or a small word boundary, then uses more text at a time for the rest. The purpose is to let the synthesizer begin before a whole paragraph exists. One tradeoff is cadence. Splitting a number or a short expression into awkward fragments can make a fast response sound hesitant. Listen to the entire sentence and inspect breaks between phrases. [Phonon model card](https://huggingface.co/gradium/phonon-31m-en/raw/92741c5b07d085ff840e26fea8ce43110b87852f/README.md) [Caller measurements](measurements.json)

### How much speculation helps

In PredGen, the greedy strategy reduced measured audio latency from 726 to 374 ms on a sample of 100 LMSys prompts. On 80 MT-Bench prompts the corresponding change was from 1,233 to 764 ms. The same technique crossed the target on just one of those two sets. Its main experiment streamed simulated text and excluded recognition. A number from that experiment cannot stand in for a WebRTC or telephone measurement. [PredGen](https://arxiv.org/abs/2506.15556)

There is also a cost to opening too many drafts. In LTS-VoiceAgent, removing a semantic trigger increased evaluations per BigBenchAudio example from 2.05 to 6.28. The proportion of interrupted evaluations increased from 9.76% to 56.37%. The reported time to first sentence across the main tasks was roughly 332 to 415 ms. That endpoint still leaves voice rendering and delivery to measure. For this demo, track proposals, replacements and cases where the final answer differs from what started to play. Excessive revisions can compete with the final request for the same small machine. [LTS-VoiceAgent](https://arxiv.org/abs/2601.19952)

### Where fine-tuning fits

A small supervised adapter can change how a model responds. Relevant goals include speaking in ordinary sentences, saying when information is missing and asking a useful clarifying question. A language adapter cannot remove audio packet buffering, restore a word the recognizer dropped or provide access to a caller's calendar. A shorter explanation may reduce total call length while leaving the time to the first word essentially unchanged. The test needs both measures.

For a fair comparison, keep the audio, voice, room, decoder, temperature and pause setting fixed.

1. Give the original model a simpler prompt as a second baseline.
2. Train the adapter on unrelated conversations and select a checkpoint with separate validation examples.
3. Test all three on the same new call, including a correction and a request that the agent cannot fulfill.
4. Count unsupported answers and long pauses beside latency.

If the new weights only shorten answers, describe that as a conversational improvement. Only the stereo measurement can justify a speed claim. [Caller measurements](measurements.json)

## Checking the result on new conversations

The development call walks through a trip, a question that needs context, two workshop details, a request to book something, a change of destination and an interruption. The caller was recorded ahead of time. Each reply was generated in the live pipeline. The workshop notes are facts a person could supply at the beginning of a call. The test separates them from what the agent hears later and asks an unrelated follow-up to expose confusion between the two. [Development calls](development/measurements.json)

| Development call | Median gap | Starts under 500 ms | Slowest |
| --- | ---: | ---: | ---: |
| LiveKit Agents | 478 ms | 7/8 | 501 ms |
| Pipecat | 419 ms | 8/8 | 480 ms |

These development examples show what is possible. In the LiveKit call, just six milliseconds separated a 495 ms success from a 501 ms failure. Normal variation between runs is larger. [Development calls](development/measurements.json)

### A harder check with public audio

The Pipecat benchmark supplies 1,000 English samples. The project selected the questions lasting one to six and a half seconds that ended in a question mark. Two named-person clips were set aside before playback, leaving 31, including two different recordings of the same question. Every clip starts a new conversation with no notes. Only the evaluation program receives the reference transcript. [Speech dataset](https://huggingface.co/datasets/pipecat-ai/stt-benchmark-data/raw/main/README.md) [Pipecat benchmark](https://github.com/pipecat-ai/stt-benchmark/blob/main/README.md) [Caller measurements](measurements.json)

Before running the agent, the evaluator marks the end of speech in each reference clip. It aligns the waveform to the recorded left channel and checks the last half second independently. Trailing sounds can be ambiguous. A start counts as **in range with margin** if the gap still qualifies when the estimated end of speech shifts 30 ms earlier or later. The 30 ms shift tests sensitivity. Actual uncertainty varies by recording.

| On-device public run | Timed | Median gap | 95th percentile | In range | In range with margin | Useful and in range |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| LiveKit Agents | 31/31 | 493 ms | 688 ms | 15/31 | 11/31 | 4/31 |
| Pipecat | 30/31 | 456 ms | 680 ms | 19/31 | 17/31 | 4/31 |

Both medians clear the target. Only **34 of 62 attempts** started in range. An AI-assisted review of the response text and selected audio rated nine replies per framework useful, including four per framework that started in range. Partial answers, unsupported claims and uncertain instructions got no credit. The review is a conservative judgment, without independent human grading. The last column uses the onset of a useful reply. The specific fact a listener wants may come later in the sentence. [Caller measurements](measurements.json)

The Pipecat recording of the origami question contains a clock discontinuity during the question and two recognized segments. Its precise timing is uncertain. It remains in the denominator. The same kind of discontinuity in another call occurred well after the reply began and left that measurement intact. LiveKit ran first, with six saved calls retained across a restart. This was a shared machine under varying memory pressure. These results do not establish a general speed ranking. [Caller measurements](measurements.json)

Three failures show why the separate columns matter.

| Sample | Caller or context | Agent response |
| --- | --- | --- |
| 749 | The caller paused inside a question about origami techniques. | LiveKit started about 367 ms early and the recognizer substituted different words. The model then described an unrelated dish. |
| 233 | The caller asked for confirmation. | The agent promised to send a message even though it had no sending tool. |
| 306 | The agent did not know the city. | The agent named a waterfront district. |

A longer pause threshold could help with the first case. The other two require better handling of missing information and capability limits. [Development calls](development/measurements.json) [Caller measurements](measurements.json)

### What the telephone test can establish

Run the same voice stack over an authenticated local SIP call with 8 kHz PCMU audio.

1. Keep the questions, order, background information and interruption point the same. Change one eagerness setting at a time.
2. Record the outgoing question and the decoded audio returning to the caller.
3. Check that setup succeeded, the negotiated format was correct, packets were accounted for and the call ended cleanly.
4. Report setup time separately from the gap after each question. [Caller measurements](measurements.json)

High eagerness may save time when the answer is waiting for permission to play. It saves little when generation or synthesis is still underway. A hesitant caller exposes the competing risk. Include trials with meaningful internal pauses, listen for an early response and verify which words entered the conversation history. When the user interrupts an answer, continuing audio from that answer cannot qualify as a fast response to the new question. [LiveKit turn tuning](https://docs.livekit.io/agents/logic/turns/tuning/) [Full-Duplex-Bench](https://arxiv.org/pdf/2503.04721)

A local SIP connection exercises telephone coding, packet pacing, the bridge and the agent. A customer using a handset also encounters the access network, carrier routing and device buffers. State the route beside every number. A claim about that customer's experience needs an actual call through a carrier, measured at their end.

For the demonstration, play a successful exchange and a failure, then let a reviewer introduce a new fact and correct it in a later turn. Keep the agent's transcript visible alongside the recording. A surprising failure can then be traced to the words recognized, the answer chosen or the moment playback began. The most informative summary gives the number of useful, in-time replies out of all attempts and links to the evidence needed to check them.
