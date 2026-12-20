# How the agent got faster

The [caller study](README.md) measures what came out of the other end of the call. These smaller experiments explain the design decisions. Their separate timers cannot be added to predict the result of a call.

## Start earlier

One recorded question can take three paths. We used the same audio, background facts, high eagerness and model names for both frameworks in each comparison. This development build used an earlier pause guard and picked the first complete text phrase. Numbers in the two middle columns are median milliseconds from the last input sound to the first sound of the reply. The last column requires a useful answer in time.

| What can start before the primary Deepgram final? | LiveKit | Pipecat | Both, under 500 ms |
|---|---:|---:|---:|
| Neither model nor voice | 699.2 | 821.8 | 0/20 |
| Writing the response | 521.3 | 504.0 | 7/20 |
| Writing and synthesizing a possible response | 427.7 | 500.0 | 12/20 |

The `final` control uses a single Flux socket. The `text` and `overlap` strategies also listen to a second Flux stream that can suggest wording but cannot release speech. The first comparison includes both changes. A second recognition stream begins with 40 ms of silence to stagger partial transcripts. It gets every sample of the same live caller. The second comparison changes when the first phrase goes to ElevenLabs. Starting early costs extra synthesis even if nobody hears a rejected draft. The text-only trial had eight timely starts. One continued with an unrelated explanation of a fan and lost credit. In the LiveKit final-only recording, a 128-sample clock correction occurred between the first and second turns, outside both timing windows.

Early work has a measurable cost. Across those 20 turns the final strategy sent 46 answer requests to OpenAI, text preparation sent 164, and full preparation sent 162. These counts exclude intent checks. Full preparation reserved 3,006 ElevenLabs character units for 1,075 units released. The two text-only controls reserved 1,113 and 1,268 respectively. The meter allows two extra characters for each synthesis request. Billing can differ from these estimates.

## Trade speed for patience

On the same repair café conversation over authenticated SIP, we changed the agent's quiet-time policy. Deepgram stayed at 0.30 for an eager result and 0.80 for a final result. These names describe **the application's eagerness**, separate from the historical OpenAI Realtime control. Each worker heard ten questions at each level.

| Setting | Nominal quiet target | LiveKit p50 / p95 | Pipecat p50 / p95 | Useful under 500 ms |
|---|---:|---:|---:|---:|
| High | 220 ms | 506.8 / 896.0 | 509.6 / 859.2 | 9/20 |
| Medium | 360 ms | 567.6 / 775.5 | 554.6 / 988.8 | 4/20 |
| Low | 600 ms | 750.9 / 890.0 | 754.1 / 988.0 | 1/20 |

High reduced the pooled median from 750.9 to 509.6 ms. The two frameworks ran sequentially. Provider load and recognition varied between runs. One extra early reply changes the combined rate by five percentage points. The quiet clock uses an amplitude threshold. Quiet consonants can be inside this window while the reference speech mark still includes them. It is possible to hear a gap shorter than the setting.

High can answer during a thinking pause. An OpenAI caller paused for about 792 ms between describing a woodworking problem and asking its question. The development agent began 3,011 ms before the real end. That is a failed turn. The revised agent waits longer on background statements unless OpenAI identifies an explicit request. A repeated recording checks this failure separately from fresh conversations.

## Pick services with measured timings

- [Deepgram](deepgram.csv). On eight recorded travel questions, the India endpoint with English Flux and 40 ms packets returned its last final a median 128.5 ms after speech ended. Nova-3 on that endpoint took 415.5 ms. Flux on the default host with 80 ms packets produced a matching-window final on six of eight turns. Packet size and host both changed. This screen used an earlier, more aggressive 0.55 threshold. A split turn can produce more than one final.
- [OpenAI](openai.csv). On the second screen of twelve text prompts per combination, GPT-6 Luna Standard returned a first sentence in a median 390.5 ms. GPT-5.6 Luna Priority took 380 ms and GPT-6.2 Sol Ultrafast took 745.5 ms. GPT-5.4 nano requested at Priority returned the default tier. One pass per prompt cannot settle a close ranking. A persistent Responses WebSocket made a larger difference than the small gaps between the faster models. Warm connections are established before the call becomes ready.
- [Two simultaneous requests](hedge.csv). For 24 paired GPT-6 Luna prompts, racing two sockets barely changed the median time to a first sentence, from 368.5 to 367.5 ms. The observed p95 fell from 982 to 464 ms. The single result uses the first member of each pair. The pair result uses the earlier of the two. Both requests cost money.
- [Wording](wording.csv). On 21 questions from the development calls, leading with a short spoken thought moved median time to a complete opening from 340 to 329 ms. In six cases the opening exactly matched a draft from the preceding partial transcript, up from two. The production guidance also warns against offering unavailable lookups.
- [ElevenLabs](elevenlabs.csv). Over eight phrases per setting, Flash v2.5 with an explicit flush returned its first audio bytes in a median 174.5 ms. Automatic mode took 226.5 ms. Leading quiet audio in the flush group had a median duration of 38 ms in the probe. The agent trims leading silence with a short safety margin. The scoring clock still waits for audible speech.

## Ideas that failed

An earlier model asked to approve another draft sometimes accepted a reply about the wrong thing. That approval mechanism was removed. Joining pieces of two separately synthesized versions also lost the end of a word in a listening check. The current implementation uses intact phrases and keeps one writer for the released reply. No turn inherits prepared speech from an earlier turn.

A LiveKit pilot enabled bundled Silero by default. It was stopped and excluded from cloud scores. The cloud path now explicitly disables the built-in detector, chooses external turn handling in Pipecat and blocks ONNX inference session construction in both workers. A startup handshake for the PCM input also prevents early microphone frames from being lost while the room connects.

## Changes after the controls

The first pause fix kept both frameworks from answering partway through the long woodworking request. The full answers started at 928 and 915 ms. In a separate test, Pipecat still interrupted a short fragment, 1,513 ms before the end of the intended question. After revising the completion check, both workers waited through the three recorded hesitations. Three of the six answers beat 500 ms. The earlier failure remains in the audio index.

We compared [Deepgram streams](recognizers.csv) on 21 development inputs. For each primary decoder we looked back for the first appearance of its last wording on any permitted stream. We accepted a partial result for this diagnostic if its end probability was at least 0.04, it arrived at least 50 ms after the speech mark, or it was a final. That look-back is only a diagnostic. Live code has no reference transcript or speech mark. Punctuation and case were ignored when comparing the last wording to the source. One multi-part question split into two finals in each configuration.

| Recognition paths | Last wording matched reference | First appearance relative to caller end |
|---|---:|---:|
| English plus a staggered English preview | 17/21 | −43 ms median |
| Staggered multilingual primary with multilingual and English previews | 19/21 | −118 ms median |

The second configuration uses three paid Deepgram streams. Forty milliseconds of silence precede the primary stream. Both preview connections receive the unmodified microphone feed. Different frame alignment and model families can expose useful candidate words earlier. The primary always has to confirm the request. No alternative transcript can directly authorize playback. The India endpoint declined an explicit v1.5 handshake during screening. Successful trials record the names reported by the endpoint.

When the second OpenAI response for the same request begins with a whole phrase already voiced privately during that turn, it can win while the first response is waiting for synthesis. A confirmed choice stays locked. We retain no spoken phrase across user turns. An additional short OpenAI completion check can shorten the wait on a short request or a statement. It has no right to select an answer. These changes were tested together, so their individual effects on the final call cannot be isolated from the final comparison.

## Could the model anticipate the last words?

After the reserved runs, a [text-only experiment](completion-screen.csv) gave GPT-6 Luna 120 incomplete transcripts from the 31 LiveKit public calls. We asked for one likely continuation and an answer to that completed question. We saved cost by testing only fragments already known to be exact prefixes, out of the first seven distinct eligible fragments of each turn. The model received only the words available at the time. A live predictor would also have to spend money on prefixes that cannot match.

One request timed out. Twelve predictions matched the completed wording across ten questions. Ten of those predictions also contained an answer, covering nine questions. Even with 165 ms for synthesis, unchanged delivery delay, no extra waiting for a pause and perfect answer quality, this trial identified only **six additional questions** that might move below 500 ms. That would take LiveKit from four to ten of 31. One of the six was the noisy clock recording, where the actual pause guard would have prevented that result.

This estimate subtracts the head start of each fragment from the measured time to an opening phrase, adds 165 ms and compares that with the original worker's time to first voiced samples. No audio was generated in this experiment. It did not change any measured score. The live agent still requires matching words and does not run the suffix predictor.

Read the [research report](../../../research/notes/final_report_voice-cloud-half-second-4e1b3b.md) for the provider documentation, alternatives and caveats. [Scoring rules](PROTOCOL.md) were written before the two reserved evaluations.
