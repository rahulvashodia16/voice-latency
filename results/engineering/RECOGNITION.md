# Speech recognition and turn boundaries

A transcription can be correct and arrive too late for a useful spoken answer. A fast interim can change before the caller finishes. These experiments measure both effects separately. Only the [receiver evaluation](PROTOCOL.md) measures the half-second goal.

**What to use today.** The experimental browser launcher uses regional English Flux and a private v2 preview with a blank-only retry. The retry fixed many empty simulated phone transcripts. Heavy load can erase the preview entirely. Vocabulary and disputed-name handling are optional. Those features carry distinct error risks.

## Pace the same input through each recognizer

On the 31 previously used English recordings from [Pipecat AI](https://huggingface.co/datasets/pipecat-ai/stt-benchmark-data/tree/ea9d721efd21d6a15d7956f804070ac560936fda) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), the India English connection gave the strongest combination of word accuracy and endpoint speed among the Flux connections we tested. The [source selection](../../bench/callers/README.md) includes a repeated question. Rows describe recordings, not independent speakers.

| Recognizer | Exact transcripts | Word edits out of 223 | Median final after speech | Eventual transcript available by regional English final |
| --- | ---: | ---: | ---: | ---: |
| Regional English Flux | 28 | 4 | 262 ms | 31 |
| Regional multilingual Flux | 26 | 7 | 276 ms | 31 |
| Global English Flux v1.5 | 29 | 4 | 644 ms | 20 |
| Local preview | 25 | 11 | 212 ms | 30 |
| Scribe v2 | 30 | 2 | 807 ms | 8 |
| Scribe v3 | 29 | 4 | 906 ms | 8 |
| OpenAI transcription screen | 26 | 7 | unmeasured | unmeasured |

The last column asks when an interim first matched that system's own final. The match can be wrong. One local and one Scribe v3 clip split. Regional routing, model version, connection settings and network delay are confounded. The larger challenge variation between synthetic voices and the recorded scheduling slips make small differences especially hard to interpret. [Full table](recognition.csv) · [Sender](../../bench/recognition.py) · [Scorer](../../bench/screen_report.py)

### Could OpenAI transcription start a draft during speech?

On the 31 clips above, the [incremental transcript](https://developers.openai.com/api/docs/guides/realtime-transcription) provided the full reference words in **zero by the last sound, three by 250 ms later and 21 by 500 ms later**. Matching each stream to its own eventual words, even if wrong, gave zero, five and 26. No stream reached either match by 120 ms. Keep the local preview for early drafts.

The [replay](../../bench/uncommitted.py) concatenates only deltas observed strictly before the sender requested a manual commit. It verifies each clip, end mark, reference and final reassembly. With the minimal delay setting, the median first exact reference match among the 23 streams with one before commit was 336 ms. The corresponding median for the 28 matching their eventual transcript was 327 ms. Requiring agreement on every following pre-commit reading and the completed transcript left the counts unchanged.

Commit came 212–2,492 ms after the mark. Four commits occurred within 500 ms. Timing after each cutoff is unknown for an uninterrupted stream. The sender did not log pacing slips for this arm. These are arrival times in this replay. The service did not choose when speech ended. [Individual observations](preview/uncommitted/deltas.csv) · [Availability](preview/uncommitted/availability.csv) · [Sender](../../bench/transcription.py)

## Preserve a reversible local preview

The assisted path uses regional English for the primary transcript. A local Parakeet decoder can start private work from microphone audio. The primary controls the end, selection and release. A backlog drops the preview rather than replaying old speech as current evidence.

[Full-window tests](asr-window.csv) force the same file boundaries for all decoders. On 31 questions after an 8 kHz G.711 μ-law round trip the small recognizer produced six empty transcripts and only 19 exact ones. Adding very low level noise before local recognition (standard deviation eight signed 16-bit units, fixed random seed) gave 27 exact. Re-decoding only empty outputs gave 25 exact in 37 decodes. The [larger v2 checkpoint](https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8) moved from 23 to 28 exact, with one regression under always-on dither. Re-decoding only empty outputs also reached 28. This change affects the private local copy only.

[Paced tests](asr-paced.csv) sent 20 ms blocks through all three local processes. The small decoder reached an exact PCMU interim at least once on 25 questions, ending exact on 25. Small with dither reached 26 and ended exact on 25. V2 with dither reached 28 and ended exact on 26. On wideband speech v2 reached 30, ending exact on 27. Availability here uses the reference for retrospective scoring only. No worker sees the reference, speech timings or file names. [Preview harness](../../bench/preview_pace.py) · [Checkpoint verification](../../scripts/alternate_asr.py)

## Larger local replication

[The 945 additional Pipecat recordings](asr-remainder.csv) exclude the prior 55 by source ID, speech samples and normalized transcript. They cover 22,886 reference words. Each recognizer saw both linear and simulated telephone versions with and without dither. There were 7,560 completed decodes. The empty-only retry is reconstructed from the two recorded outputs. The source includes varied statements, lengths and noise. No claim of independence by speaker or training data is intended.

| Input | Model | Original exact / blank | Always dither exact / blank | Retry blank exact / blank | Original → retry word error rate |
| --- | --- | ---: | ---: | ---: | ---: |
| PCMU | Small | 314 / 241 | 418 / 0 | 402 / 0 | 36.18% → 6.69% |
| PCMU | V2 | 351 / 303 | 484 / 1 | 496 / 0 | 41.73% → 4.40% |
| Linear | Small | 442 / 0 | 433 / 2 | 442 / 0 | 5.06% → 5.06% |
| Linear | V2 | 517 / 2 | 508 / 3 | 518 / 0 | 4.02% → 3.99% |

On the v2 telephone copies, always-on dither won 176 utterances but lost 43. Selective retry won 145 and could not displace an existing answer. It required 1,248 rather than 945 decodes. A nonempty transcript need not be useful. The smaller model made fewer word errors using always-on dither on this line condition. Neither model benefited consistently from always-on dither on the wideband material. These are complete files with known boundaries and right context. The run included a pause under heavy host load, so its computation times are excluded. [Selection](../../bench/unseen_speech.py) · [Waveform and decoding code](../../bench/decoder_screen.py) · [Pairing and scores](../../bench/decoder_report.py)

The optional `v2-retry` and `small-retry` preview modes keep the primary audio unchanged. The second pass receives only the private copy at the original sample position. A new turn, pending newer speech, or an already stale block prevents the extra decode. A late result still expires. The first 945-file conclusion applies to full windows only.

## When the Mac is busy

A [sequential stress replay](asr-paced-stress.csv) used the same 31 recordings twice per model. Across the three v2 modes the final telephone preview was exact on 0 to 3 of 31 recordings. Each run dropped at least 67 late events on the telephone material alone. Maximum delay in sending a 20 ms input block reached 283 ms in one wideband run. The one-minute host load at the start of the plain and always-dither v2 runs was about 100 and 78. The smaller retry model ran later while load fell from 61 to 15. It ended exact on 25/31 telephone and 26/31 wideband recordings. Of 28 repeated empty telephone snapshots, 27 returned some text. Snapshots may repeat within a recording. This is evidence about overload behavior. It cannot isolate the effect of model size.

## Start the optional decoder without blocking the caller

The [assisted worker](../../workers/assisted.py) now starts regional Flux and the private recognizer in parallel. Only a bounded copy of the first four seconds can wait for the decoder. If initialization stalls or its queue fills, discard the optional stream. Keep sending microphone audio to the primary. The [cold-process check](../../bench/preview_start.py) replaced the network with a local sink and verified the complete primary sample hash in all seven cases.

In the [quiet run](asr-startup.csv), the sink was ready in 3.32 to 5.37 ms. The small local model took 427 ms to start and the larger variants took 765 and 796 ms. Under load the larger model exhausted its private buffer, while the sink received every sample. These sink timings exclude network setup and model service latency.

In four earlier stress cases the switch from sequential to concurrent startup reduced the time to admit primary audio from 2,348 to 8 ms for the small model and 5,169 to 3 ms for v2. Both versions preserved the input bytes. Under the same high load, the larger model missed its old timeout and overflowed the new private copy.

On the same 31 public recordings paced in 20 ms blocks, the [larger retry model](asr-paced-quiet.csv) on linear audio reached the reference words at least once in 30 cases, by the end of speech in 26, and still matched at its last reading in 27. Applying dither throughout telephone input gave 28, 24 and 26 respectively. The [loaded replay](asr-paced-stress.csv) dropped stale hypotheses and frequently missed whole questions. CPU load can erase the advantage of starting work early. The endpoint and the decision to speak still require primary evidence. [Replay](../../bench/preview_pace.py)

The matched browser study uses the larger preview with one retry of a blank decode. This retry concerns local decoding of the same samples. It sends no additional request to a provider. Voice and text provider retries are separately counted as misses under the [eligibility rules](ELIGIBILITY.md).

## Where early recognition stopped helping

The [pressure tests and prefix replay](preview/README.md) separate startup from keeping up with the microphone. Fewer decoder threads did not recover reliable head starts under contention. On the larger set of previously observed partial transcripts, combining more sentence prefixes did not materially advance the matching request. The [pacing comparison](development/pacing/README.md) covers scheduling of private drafts after the text is available.

## Give the primary recognizer a real catalog

A fixed operator list can help with a domain vocabulary. In [the first screen](field-in-1/summary.csv), a paired test after conflicting prior speech improved named fields from 10 to 12 of 16 in India. The [global screen](field-global-1/summary.csv) changed from 12 to 16. Reconnecting, clearing a previous list and restarting fresh had different effects. Those small synthetic screens motivated a larger check.

The [paired catalog experiment](vocabulary/report.md) used the same 27 terms throughout, frozen from astronomical catalogs ([NASA](https://science.nasa.gov/uranus/moons/) and [IAU](https://planetarynames.wr.usgs.gov/Page/PLANETS)) before synthesizing four voices. Trials included unrelated controls and confusable names outside the list. All 96 attempts count. Exact usable fields went from 32 to 44 of 48, including 11 to 23 of 24 in-list and 3 to 7 of 8 corrections. All 12 neutral controls remained correct. Outside the list, one gain and one loss left 9 of 12 correct. In the loss, Rosalie became Rosalind. The median paired difference was +73 ms for socket setup and +3 ms for the final. Send slip exceeded 40 ms on 27 control and 22 enabled offers. Neither shift measures response latency. [Methods archive](vocabulary/vocabulary-recipe.tar.gz) · [Offer ledger](vocabulary/offers.csv)

For a real catalog, pass a plain UTF-8 file of 1–100 distinct entries, one per line, up to 4 KiB. The operator must authorize sharing those terms with Deepgram. The same immutable file applies across calls to that server. The primary socket waits for [configuration confirmation](https://developers.deepgram.com/docs/flux/configure). [Validation](../../workers/vocabulary.py) and the [socket handshake](../../workers/voice_input.py) check the request and redaction mode. Logs omit configuration payloads. Normal transcripts can still contain a term the caller says. Keep keys, recordings and private diagnostics local. The program never builds a vocabulary from test references, the current question or expected answers.

From the project root after the local and cloud prerequisites, the following commands fetch the optional checkpoint and start a paid-capable loopback server. Calls spend credit. Set `CATALOG` to the file path. Omit the last option to use no catalog.

```sh
.venv/bin/python -m scripts.alternate_asr v2
.venv/bin/python -m control.with_keys control.app --cloud --strategy assisted \
  --preview-asr v2-dither --vocabulary-file "$CATALOG"
```

## Check the human transfer result

The [human catalog protocol](vocabulary/human/PROTOCOL.md) used 50 different public English recordings from [Google FLEURS](https://huggingface.co/datasets/google/fleurs/tree/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us), including 13 very quiet recordings. Every enabled socket received the same 100 names derived from [Unicode CLDR 47](https://github.com/unicode-org/cldr/tree/2ef784e3a4168bc2a43cd1b5b9839b6636f5899c). The catalog was fixed before selecting clips. Both recordings flagged for background interference stayed in the study after review. Two separate AI reviewers marked the source audio and judged the blinded transcripts respectively. All 100 scheduled offers completed. A corpus sex tag is not proof of distinct speakers.

There was **no measurable gain on the selected fields**. Both conditions recognized all 34 in-list places, all eight outside places and all eight control numbers in one final each. This is a ceiling result. The full sentences were much harder. Both settings got 22 of 50 exactly right. The disabled setting made 62 word errors in 997 words. With the vocabulary it made 61. A blind reviewer judged 10 versus 11 sentences to have meaning-changing errors and five each to have an added entity. The lone extra harm flag was on a sentence where both versions already garbled the surrounding phrase. The two versions differed by a question word there. The numeral survived. This judgment should not be treated as proof that the catalog caused damage.

The median paired setup increase was 81.1 ms. The median paired final difference was 5.87 ms. Send scheduling slipped over 40 ms on 40 disabled and 33 enabled attempts under host load. All sockets reported English Flux v1.0. This experiment reserved $2.00 locally. [Results](vocabulary/human/report.md) · [Detailed aggregates](vocabulary/human/summary.json) · [Sources and license](vocabulary/human/SOURCES.md) · [Rebuild kit](vocabulary/human/human-terms-methods.zip)

For a specific business glossary, test similar names outside the list before enabling it. These results give no reason to load a general list by default.

## Keep protected details intact

In [192 isolated recognitions](quantities/summary.csv), four voices each spoke 12 requests with calculations, variables, times, negation and corrections. Each waveform went to all four conditions. The regional English decoder returned 41 of 48 exact transcripts from simulated PCMU, 42 on wideband and 41 with low-level noise added to the PCMU copy. Global English v1.5 returned 38, with one missing transcript. Global and regional endpoints differed substantially. See the actual slips and [paired changes](quantities/contrasts.csv) before interpreting those timings.

A numerical match alone hid meaningful errors. The regional PCMU path kept the sequence of numbers on 43 of 48. One utterance changed “not” to “north” and one lost a variable. A spoken “eight” could sound like an article and a real algebraic “A” could become “eight”. An unconditional rewrite would introduce errors in the opposite direction. The live policy never silently changes a disputed number into a different number. It also protects polarity, corrections and action words from the optional alternative-word hint. Recognition or the answering model can still be wrong. [Inputs](../../bench/quantity_calls.py) · [Details](quantities/trials.csv) · [Policy](../../workers/turn_policy.py)

## Detect a number that needs confirmation

On [48 synthetic requests per condition](quantities/summary.csv), regional Flux preserved the number sequence in 45 wideband recordings and 43 telephone simulations. The latter included 41 exact transcripts. Adding dither to the primary telephone stream gave 42 number sequences and 41 exact transcripts. A substitution of a letter for a spoken number can change a calculation even when word error is low. The primary audio path remains unchanged.

The [offline alignment screen](../../bench/protected_alignment.py) compares differences near numbers, actions and negations. It requires unambiguous anchors in the unchanged words. It produces a flag only. Scores use an independent reference after the flag has been produced. A strict capture requires both an error in the primary's protected words and an exact alternative for the entire utterance. Flagging a correct protected sequence is a false alarm.

In the [regional PCMU replay with local dither](quantities/aligned-8.json), seven primary protected sequences were incorrect. Five had an exact v2 alternative. Alignment found four of those five versus one for the single-span rule. Each rule produced one false alarm. Requiring both local models corroborate the difference gave the same four captures and one false alarm as aligned v2 alone. The results on [untreated audio](quantities/aligned-0.json) were less consistent. These full utterances included future audio unavailable during the live decision. They cannot justify rewriting a number, or establish that a second model pays for its delay. [Reproduction and metric definitions](../../bench/alignment_report.py)

## Human numbers on matched telephone and wideband audio

We tested 48 new English readings from [Google FLEURS](quantities/human/SOURCES.md) with 17 target values. Each had a count, duration or measurement and a unit. Twenty-two readings used **two**, so a large share of these scores depends on one value. The [selection plan](quantities/human/PLAN.md) excluded the earlier panel, kept the waveforms intact and separated review labels from replay. A blinded AI listener checked each source before recognition. [Selection and scoring code](quantities/human/human-numbers-methods.zip) · [Checksum](quantities/human/human-numbers-methods.zip.sha256)

| Input to regional Flux | Target amount | Amount and unit | All protected details | In one final |
| --- | ---: | ---: | ---: | ---: |
| Wideband | 45/48 | 44/48 | 43/48 | 41/48 |
| PCMU round trip | 44/48 | 44/48 | 43/48 | 39/48 |

The [cloud results](quantities/human/line/report.md) count quantity, modifiers, polarity and the complete number sequence. Each route won one paired comparison and lost one. Each had three missing results, including one terminal failure. The host went to sleep during collection. We kept the first 22 attempts, including failures, and [resumed](../../bench/line_resume.py) the 74 untouched entries in order. The timing metadata in this diagnostic uses the file boundary. We make no speech-end speed claim from it.

In [384 local full-utterance decodes](quantities/human/decoder/report.md), the larger preview model preserved all protected details on 34/48 telephone copies. Retrying only empty decodes with low-level noise raised that to 43/48 with ten additional decodes. Applying noise on every telephone copy reached 46/48. On wideband audio the respective results were 45, 46 and 44. The smaller preview model rose from 38 to 43 on telephone audio with either technique. [Paired results](quantities/human/retry.csv)

An accurate second reading does not tell the agent when to trust it. In the [telephone disagreement check](quantities/human/aligned-8.json), the aligned v2 rule caught one confirmed protected error and raised two false alarms. Requiring agreement between both local models caught none. We kept automatic replacement of spoken numbers disabled. These figures cover read speech with fixed file boundaries. They cannot establish that a live agent would hear, understand and answer correctly.

## Distinguish names out loud

When enabled, the name check considers two competing readings that are both present in the caller's notes. It can also detect two capitalized names with an identical pronunciation and stress, even when both recognizers agree. It uses a [derived pronunciation index](../../workers/lexicon/LICENSE) from a [fixed CMUdict revision](https://github.com/cmusphinx/cmudict/tree/74790861f652b15e4ac49015a90074ad62a27690). The compiler sees no examples or reference answers. The default remains off. [Index compiler](../../scripts/soundalikes.py) · [Eligibility](../../workers/phonetics.py) · [Model instructions](../../workers/answer.py)

On [66 paired requests](dispute-strength-01.csv) with a disputed word, the larger model delivered 64 useful texts against 40 for the smaller one. Median time to the first sentence increased from 367 to 520 ms. A failed request remains in the denominator. This is a text comparison. A written distinction may be inaudible.

[Twenty-four isolated browser calls](names-audio-01/summary.csv) covered two synthetic voices, six prompts per voice and two workers. Each used ordinary notes and the microphone. An AI listener heard the returned audio with timing and worker hidden. Fifteen passed all three content checks. Six had multiple primary endpoints, including five otherwise useful replies. Ten passed content and single-turn checks. None met the half-second target. Median start was 1,135 ms on LiveKit and 1,095 ms on Pipecat. The expensive model was requested 13 times. The local preview was available on every call.

Three of four gate replies guessed a location. An interim repeated a common noun already in the question at the name's position. That blocked consideration of two genuine spellings. The revised rule considers the two spellings from the notes when that repeat affects exactly the name slot. It leaves the original text intact. A separate blinded listener found the two spellings distinguishable on all [four targeted repeat calls](names-echo-01/summary.csv). They took 1,372 to 2,275 ms. This repeated development sample cannot establish a general accuracy gain. The first trial also found two mishearings of a job category as a person's name and two unsupported inferences about availability.

A [retrospective replay](name-lead.csv) tried spending one early request on the first complete-looking question with a name collision. Only five of twelve possible launches had an eligible later match to the reconstructed prompt. The median potential lead among those five was 335 ms. The replay cannot verify the actual model input or timing of a speculative completion. The more expensive dispute call still waits for selection and permission. [Call generator](../../bench/name_calls.py) · [Scorer](../../bench/name_report.py) · [Replay](../../bench/name_lead.py)

## Pauses inside a corrected question

Of [197 early end requests](development/end-requests.csv) in earlier development calls, 44 of 158 based on ordinary updates were followed by more caller speech. Three of 39 requests based on an explicit eager end were followed by more speech and one went unconfirmed. The groups differ in question type and acoustic evidence. The worker now permits at most one manual request per primary turn. Only a primary eager end can shorten the normal acoustic wait for Flux. [Worker](../../workers/adaptive.py) · [Socket guard](../../workers/voice_input.py) · [Audit](../../bench/endpoint_risk.py)

On [three troublesome recordings replayed in both workers](names-pauses-01/offers.csv), native ending produced two split turns out of six and the guarded manual policy produced four. All twelve answers identified the intended room or the corrected start time. One repeated a syllable after a break. Requiring a single final left four correct native and two correct guarded answers. One native recording failed timing alignment. **Zero of twelve** qualified within half a second. Joining fragments before release protected the caller from a stale answer here, but neither approach eliminated splits. This is a targeted development replay.

The [last-word timing check](word-timing/README.md) found that 18 of 28 exact regional English transcripts ended their last word before the supplied human speech mark. A later patch of quiet cannot tell us which sounds the decoder missed. Keep the acoustic check for resumed speech.

## Can a second cloud recognizer predict the final reading?

In a loaded [paired streaming replay](interim/README.md), Flux and Nova-3 together gave two more chances to see the eventual Flux request before the end than Flux alone. Neither supplied the same request 200 ms early. Full-file accuracy, an early correct guess and an early guess the worker could reuse are different measurements. The live candidate still uses a single primary in assisted mode.

## When the local preview disagrees across a split

A [frozen replay](development/word-alignment/criteria.md) used the local words already seen by selection and compared the choices to scripts only after freezing the proposed hints. Across 40 development calls, 341 primary selections were confirmed and 28 already carried a hearing hint. Allowing unique interior matches across continuations, or also allowing supported last words, added **zero** hints in 313 eligible cases. Precision is undefined. [Counts](development/word-alignment/summary.json)

Of 88 lexical disagreements that passed a simple word filter but failed later checks, 70 matched the primary, ten matched the local preview, four matched neither and four were ambiguous. All ten local matches came from three word positions in [a single synthetic script](spoken-output/README.md). “Kites” became “cards” and “kits” became “kids” despite primary scores from 0.999 to 1.0. Repeated local observations still favored the wrong word in nine of thirteen comparisons. A high score can be wrong. Replacing it whenever an earlier local word differs would introduce many more errors here. Keep the exact primary and the existing bounded evidence path. Script agreement alone cannot establish correctness on a live microphone.

## Should a private preview remember a pause?

[Holding an unfinished clause](preview/selective/README.md) first appeared to help. When [exactly the same first clause](preview/transfer/README.md) was followed by a continuation or a separate question, all five early gains on continuations had a matched separate question with old words mixed in. Keep the ordinary private reset.

## Short letter sequences

The [72-clip letter test](hearing/letters/README.md) found five missing sequences across 24 targets. Neither the private final reading at selection nor a second acoustic comparison recovered one. Pronunciation was ambiguous on several clips. A control also showed an incorrect private suggestion that sounded like a term in the notes.

## Can a continuous decoder supply the last words sooner?

The [four-decoder comparison](preview/streaming/README.md) kept 1,776 replay attempts. Across two presentations of each public question on linear audio, Parakeet v2 with one blank retry had 45 stable matches before the last sound in 62 attempts. Nemotron had two and Zipformer zero. Lengthening the reset recovered several interrupted phrases, with a [risk of joining independent requests](preview/transfer/README.md). For numbers, many lexical matches still lacked the exact wording the writer needed. A [separate live experiment](development/spoken-integers/PROTOCOL.md) tests predicting a spelling privately without changing what the recognizer says.

