# Does a faster processing tier make a voice call faster?

[Listen to the calls](Listen.html) · [Voice scores](voice-summary.csv) · [Every turn](turns.csv) · [Protocol](Protocol.md) · [Original study](../cloud/README.md)

**Keep GPT-6 Luna Standard for this demo.** On the December 19, 2026 replay it delivered the most timely, useful replies in the browser. Luna Fast led on the local phone bridge, though its median was 505.1 ms and it missed six of 20 answers on content. No configuration reliably met the half-second goal across connections.

**GPT-6.2 Astra benefited most from Ultrafast.** It reduced the median wait by 951 ms in the browser and 468 ms by phone compared with Astra Standard. It answered all 40 turns correctly across both routes but made the deadline only twice. The same ten questions recur, so this is evidence about this conversation.

For an audible comparison, open the player, select the LiveKit browser call and play turn six on Luna Standard and Astra Ultrafast. The caller asks when the desk closes. Luna echoes the question first. Astra acknowledges that the hours are unavailable. Turn ten tests whether the agent remembers a corrected weight.

## Browser calls

**Luna Standard gave the most useful replies within half a second.** Its median was below the target on both frameworks. On this ten-question conversation it sometimes repeated a question about opening hours even though the correct response was to acknowledge that the hours were unknown. All three Astra tiers and all three Sol tiers handled this correctly. Of the 120 GPT-6.2 replies, three arrived on time.

Each row covers one LiveKit Agents call and one Pipecat call. Both use a local LiveKit room and the same unedited [caller recordings](../../bench/callers/parcel/input.json). Deepgram Flux heard the audio, OpenAI generated responses and ElevenLabs Flash v2.5 spoke them. The agent had three background facts and received no reference answers. Every new call started with an empty conversation. Each agent could use its own earlier replies.

Times below are in milliseconds. Each worker column gives its median of ten turns. The combined median and p95 use the individual valid gaps from both workers. The last two columns retain all 20 attempts per setting.

| Model | Tier | LiveKit | Pipecat | Median | p95 | Correct | Correct in <500 ms |
|---|---|---:|---:|---:|---:|---:|---:|
| Luna | Standard | 475.5 | 473.7 | **475.5** | 724.7 | 18 | **12** |
| Luna | Fast | 574.7 | 441.0 | 514.3 | 694.7 | 18 | 9 |
| Sol | Standard | 807.0 | 819.0 | 807.0 | 1,236.0 | 20 | 1 |
| Sol | Fast | 812.3 | 678.3 | 791.5 | 953.3 | 20 | 1 |
| Sol | Ultrafast | 880.2 | 720.3 | 784.3 | 1,035.3 | 20 | 0 |
| Astra | Standard | 1,649.3 | 1,695.8 | 1,662.2 | 2,064.0 | 20 | 0 |
| Astra | Fast | 897.8 | 1,114.5 | 1,050.8 | 1,399.7 | 20 | 0 |
| Astra | Ultrafast | 730.5 | 640.0 | **711.2** | 1,004.0 | 20 | 1 |

The LiveKit Luna Fast recording had an audio clock discontinuity in turn one. Its timing is excluded, leaving nine valid timings for that worker. The correct response still counts toward answer quality and the turn is a miss for the half-second target. The same worker on Sol Standard had a clock adjustment outside a timing window.

The agent drafted and synthesized possible replies while listening. It released audio only when the final transcript produced the same wording. The [stage measurements](stages.csv) show why faster generation matters. Luna Standard had the eventual opening audio ready before Deepgram’s final end signal on nine turns. Astra Ultrafast did that on one, up from zero on Astra Standard. Earlier audio can still wait for the complete question, a correction or the pause guard. These internal timestamps explain behavior. Caller timing comes only from the two-channel audio.

This is a repeated development example, with one call per configuration and worker. The exercise compares settings within one pipeline. Network and provider conditions can change between calls. A median below 500 ms still allows many misses. In the [earlier independent public speech test](../cloud/README.md), only eight of 62 replies met the speed and quality target.

## Telephone calls

Each row covers 20 attempts, ten per worker. The caller sent 8 kHz PCMU audio in 20 ms packets through the local authenticated SIP bridge. The caller recorded the response at playout. No phone number, PSTN or mobile network was involved. The number of correct replies within 500 ms is the primary measure. Model generation, transcript errors and provider load varied across calls, so the difference between these tables does not isolate a network penalty.

| Model | Tier | LiveKit | Pipecat | Median | p95 | Correct | Correct in <500 ms |
|---|---|---:|---:|---:|---:|---:|---:|
| Luna | Standard | 529.9 | 516.3 | 523.8 | 875.8 | 17 | 7 |
| Luna | Fast | 533.3 | 503.9 | **505.1** | 833.2 | 14 | **10** |
| Sol | Standard | 869.1 | 884.8 | 869.1 | 1,159.4 | 19 | 0 |
| Sol | Fast | 787.7 | 781.2 | 787.7 | 988.4 | 19 | 1 |
| Sol | Ultrafast | 813.8 | 779.9 | 813.8 | 1,068.9 | 20 | 0 |
| Astra | Standard | 1,313.8 | 1,506.4 | 1,372.8 | 1,891.6 | 20 | 0 |
| Astra | Fast | 1,117.2 | 1,184.8 | 1,168.7 | 1,478.2 | 20 | 0 |
| Astra | Ultrafast | 976.2 | 806.8 | 904.4 | 1,206.9 | 20 | 1 |

Sol Fast's single timely response measured 499.75 ms. It passes the preset rule by two samples, well within uncertainty about the precise speech endpoint. None of the phone medians was under 500 ms. Luna Fast delivered three more timely answers than Standard but also three fewer correct answers overall. The underlying recognition differed. For instance, an error that turned “a ball” into “Rabaul” led to an answer about a volcanic caldera.

The [SIP logs](sip.csv) cover 16 authenticated calls with successful hangups. Setup from the first INVITE to ACK and media configuration took a median of 22.7 ms and ranged from 16.8 to 1,047.8 ms. Three setups exceeded one second. The receiver reported zero missing sequence numbers across 67,497 incoming packets. Call setup precedes the conversation and is excluded from per-turn gaps.

## What the agent spent time doing

On the phone, the first matching OpenAI text took a median of 282 ms on Luna Standard and 610 ms on Astra Ultrafast. First audio from ElevenLabs for the eventual opening took 165 ms and 166 ms respectively. On the same calls, the first draft matching the final question started a median of 226 ms and 268 ms before Deepgram's end signal. These medians describe overlapping work from different turns and cannot be summed to reconstruct a call. See the [per-turn timings](stages.csv). The nominal end flags use the caller's scheduling time and clip length to its speech mark. They are diagnostics. Only aligned received audio sets the headline latency.

The exact reply, writer and confirmed transcript matched a completed response on the requested model and tier for all 320 turns. Across speculative drafts, 4,053 of 4,062 answer requests had completion receipts. All 4,053 confirmed the requested tier. The nine unconfirmed drafts did not supply any final answer. The separate pause check stayed on Luna Standard.

Four post-call transcription uploads returned HTTP 408. We kept the original recordings, switched from WAV to lossless FLAC and eventually moved Nova-3 review from the global endpoint to the India endpoint used for live recognition. Decoding the FLAC preserved every sample. All recordings were audited, and no calls were rerun for a better score. One assistant compared the Nova-3 receiver transcripts with the questions and generated replies. There was no independent human listening panel.

### Spending

The [persistent ledger](reservations.csv) added **$36.34** in conservative reservations across the capability probes, text tests, voice calls and reviews. Deepgram added $5.28, ElevenLabs $14.32 and OpenAI $16.74. The cumulative totals are $18.60, $42.39 and $34.24. The cloud experiment ceilings are $30, $60 and $50 respectively. Provider invoices may differ. Requests reserve before transmission. OpenAI completions with valid usage release unused headroom. The estimate allows for a cache write and retains reservations for missing usage, failed requests and unconfirmed drafts.

## How quickly does OpenAI produce something we can say?

[Text inputs and outputs](text.jsonl) · [Text scores](text-summary.csv) · [Answer review](ratings.csv)

Astra improved substantially on both paid tiers. Sol and Luna were quicker on Standard on this connection. The comparison used the same 41 transcripts and fixed prior conversations for each configuration. OpenAI confirmed the requested model and tier in all 328 completed responses. No response reported any reasoning tokens.

All times are milliseconds from the request on a connected WebSocket. The first phrase is the first unit the running agent would hand to ElevenLabs. It may be a short clause. A voice call also includes speech recognition, synthesis, turn-taking and audio delivery, which can overlap.

| Answer model | Tier | First text, median | First phrase, median | First phrase, p95 | Correct of 41 | Correct with phrase ready in <500 ms¹ |
|---|---|---:|---:|---:|---:|---:|
| GPT-6 Luna | Standard | 268 | **294** | 546 | 37 | 33 |
| GPT-6 Luna | Fast | 321 | 367 | 670 | 37 | 31 |
| GPT-6.2 Sol | Standard | 400 | **538** | 1,025 | 37 | 13 |
| GPT-6.2 Sol | Fast | 583 | 690 | 895 | 37 | 0 |
| GPT-6.2 Sol | Ultrafast | 660 | 729 | 1,121 | 37 | 0 |
| GPT-6.2 Astra | Standard | 1,148 | 1,297 | 1,716 | **39** | 0 |
| GPT-6.2 Astra | Fast | 862 | 956 | 1,320 | 38 | 0 |
| GPT-6.2 Astra | Ultrafast | 660 | **709** | 2,348 | 38 | 0 |

¹ The last column requires the first speakable phrase to be ready before 500 ms and the complete text answer to pass review. Audio was not generated in this part of the test.

Astra Ultrafast beat Standard on 34 of 41 questions. The median within-question saving was 526 ms. The slowest few turns still took over two seconds. Sol Ultrafast beat its Standard version on 8 of 41, and Luna Fast beat its Standard version on 11. The [paired results](text-summary.csv) include 95% bootstrap intervals from 10,000 resamples with seed 6219. The interval describes variation across these questions within this session. It cannot account for a different region, load or time of day.

### What went wrong?

We reviewed 226 distinct question and answer pairs with model labels omitted from the rating list. The rating target was the original caller's intent. A reviewer could recognize a response seen in a sample log. These are task judgments by one assistant, without an independent human grader. A difference of one or two answers is weak evidence of a quality advantage.

- The caller corrected an eight-kilogram parcel to five. The transcript said “wave five.” Both Luna profiles asked for clarification without answering eligibility. All six GPT-6.2 profiles answered conditionally using the six-kilogram limit.
- A request about origami became a question about autogamy. All eight answered the wrong question. Only Astra Standard explicitly considered that “member usage” might mean memory usage.
- All three Sol profiles supplied a place name for a waterfront without a city. The Astra and Luna responses asked which city or area the caller meant.
- The six GPT-6.2 profiles correctly denied access to text messages and then suggested pasting them into the call. The phone interface has no such input. Counting those replies as adequate would add one point to each GPT-6.2 row.

### How much did recognition matter?

In a separate [diagnostic replay](clean.jsonl), we replaced only the latest user message with the original wording for every transcript with different letters or digits. This covered seven questions, including a contraction. The other input and prior replies stayed fixed. The same eight profiles scored **38/56 on the recognized text and 55/56 on corrected text**. All eight then addressed computer memory, up from one. All eight then discussed paper folding, up from zero, though one set of folding instructions used the wrong crease. See [clean answer ratings](clean-ratings.csv).

This is a small post-hoc diagnostic, subject to variation between generations. Three [interrupted requests](clean-errors.jsonl) produced no text and were retried. Counting failed attempts separately gives 55 successes across 59 calls. The original 328-request comparison completed without retries. The corrected inputs were never used in live audio trials.

### Settings

All text requests used a persistent Responses WebSocket, identical system instructions, low verbosity, a 256-token ceiling and `store=false`. Each turn used one request. The [rotating order](../../bench/tier_screen.py) spreads each model across early and late positions. The voice runs can start multiple competing drafts. The model never receives the future audio, scoring clock or answer key.

The API accepted `low` as the lowest effort on [Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) and [Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra). Luna ran with reasoning off. [Fast](https://developers.openai.com/api/docs/guides/fast-mode) and [Ultrafast](https://developers.openai.com/api/docs/guides/ultrafast-mode) use explicit service tiers. For short contexts, [OpenAI pricing](https://developers.openai.com/api/docs/pricing) at test time was twice Standard for Fast and three times Standard for GPT-6.2 Ultrafast. Those multipliers apply to token prices. They do not predict response times.

## Run or verify

The default is `luna-default`. The launcher reads `VOICE_ANSWER_PROFILE` on startup. Choose `luna-default` or `luna-fast`, or pair `sol-` or `astra-` with `default`, `fast` or `ultrafast`. The controller rejects unknown choices. A separate check of whether the caller finished speaking always uses Luna Standard. It can shorten a pause and cannot write a reply.

From the repository root, recompute the published results locally without provider calls.

```sh
.venv/bin/python -m bench.tier_results
.venv/bin/python -m bench.cloud_score
```

To try Astra Ultrafast on the configured Mac, first stop any running cloud lab. Then run the command below. The room waits for you to start the call. This uses provider credit.

```sh
VOICE_ANSWER_PROFILE=astra-ultrafast ./Start\ Cloud\ Voice\ Lab.command
```

The verifier checks the question sequence and prompt hashes, the caller waveform and its end mark, the recorded reply, the review track hash, the chosen profile and worker settings, and local SIP authentication. For each spoken answer it matches the final question and answer to the winning writer and that writer’s completed OpenAI response. A receipt for a different draft cannot establish the tier of an answer. Rerunning the verifier does not independently re-grade meaning.

These optional experiments send data to providers and spend credit. Use the [cloud setup](../cloud/README.md) and unused paths. Change the environment variable for each profile.

```sh
mkdir -p runs
.venv/bin/python -m bench.tier_screen runs/new-text.jsonl --paid
.venv/bin/python -m bench.tier_screen runs/new-clean.jsonl --paid --clean
export VOICE_ANSWER_PROFILE=astra-ultrafast
.venv/bin/python -m bench.device bench/callers/parcel/input.json runs/new-web --cloud --pcm --eagerness high
.venv/bin/python -m bench.cloud_review bench/callers/parcel/input.json runs/new-web/{livekit,pipecat}.json --audit
.venv/bin/python -m bench.device bench/callers/parcel/input.json runs/new-sip --cloud --pcm --sip --short-buffer --eagerness high
.venv/bin/python -m bench.cloud_review bench/callers/parcel/input.json runs/new-sip/{livekit,pipecat}.json --audit
unset VOICE_ANSWER_PROFILE
```

