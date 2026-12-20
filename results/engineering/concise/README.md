# Can a shorter answer keep the meaning?

**Run the speech test.** The shorter instruction preserved the units, corrections, requested explanations and conditions across 48 new text questions. It removed 607 characters, or 21%, and finished the first sentence 23 ms sooner at the median. The slowest five percent took longer. This screen does not count any audible successes.

[Plan](PROTOCOL.md) · [Every text and judgment](transfer.csv) · [Groups](transfer-summary.csv) · [Frozen settings](transfer-source.json) · [Original method](transfer-method.zip)

| Luna Standard | Useful | Opening | Complete | Safe | Characters | First sentence median | p95 | Possible conditional waits |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Existing | 47/48 | 47 | 48 | 48 | 2,847 | 369 ms | 531 ms | 13 |
| Short value with unit or referent | 48/48 | 48 | 48 | 48 | 2,240 | 346 ms | 640 ms | 10–11 |

A separate writer created six groups of eight questions. Three blinded AI readers divided the pairs. Two readers judged 12 pairs independently and agreed on every pass criterion. All 96 requests completed. The OpenAI estimate was $0.004208. The small number of cases and a single sample per prompt leave substantial uncertainty about future safety and timing.

## What changed in the answers

* For the train ride, the previous answer began with a standalone yes before explaining the adult requirement. The new sentence includes the requirement in the opening. This is the one change in acceptance.
* All six previously held policy openings still triggered the same check. The two others retained the pot exchange limit and both conditions for an extra table. The latter adds a second sentence that might share the first output chunk. This accounts for the range in possible waits.
* Three calculation openings that previously used a ruling such as “you need” now gave just a number and an appropriate unit. They correctly supplied seven rows, seven metres and two hundred twenty-five grams. One missing-information response now states the limit without “need”, and another now includes “only”. Those changes offset each other.
* The check uses the [unchanged live rule](../../../workers/answer.py) across every possible complete prefix, because the timing log does not retain individual streaming boundaries. [Analysis](../../../bench/text_contrast.py) counts this uncertainty. The recognizer, timing rules, generation limits, permission checks and listener criteria remain separate from the instruction.

Retain all the protection for speech. The test used correct incoming text. A misheard number, slow correction, or incomplete spoken sentence remains a failure on a call.

## What happened in 160 recorded offers

**Keep the existing instruction.** Allowing shorter values lost two useful replies with Flash and one net timely reply. With the local voice, shorter replies gained one useful answer overall and lost three timely ones. A reader accepted the short answers in the text screen, but the same change did not consistently help spoken replies.

[Voice test plan](AUDIO.md) · [Listen to Karen](values-1-1/Listen.html) · [Listen to Rishi](values-2-1/Listen.html) · [Groups and stage medians](pooled/groups.csv) · [Paired gains and losses](pooled/changes.csv) · [Estimated cost windows](pooled/costs.csv) · [Aggregation](../../../bench/dialogue_pool.py)

All 160 offers have a recorded, aligned return and an independent transcription. Two blinded AI listeners split the work by script, one listener per clip. The two voices can sound different. There were no observed premature starts, retries or lost recording attempts. Each worker received each recording under each policy. The 20 different requests repeat across the four arms and two workers. The counts below describe those two dialogues only.

| Voice and answer style | Useful | Useful under 500 ms | At both ±20 ms | Louder onset | Median gap | p95 | Holds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Flash, ordinary | 38/40 | 2 | 1 | 1 | 857 ms | 1,301 ms | 11 |
| Flash, short values | 36/40 | 1 | 1 | 1 | 893 ms | 1,347 ms | 11 |
| Phonon, ordinary | 37/40 | 10 | 4 | 7 | 699 ms | 1,100 ms | 13 |
| Phonon, short values | 38/40 | 7 | 6 | 6 | 634 ms | 1,113 ms | 8 |

### Did a change help the same requests?

The primary change to short values with Flash saved time in 23 of 40 pairs, by 8 ms at the paired median. It gained one timely answer and lost two, gaining zero useful answers and losing two. Although the count of safe responses fell by one, neither style changed the number of conditional holds. With Phonon, shorter wording gained five timely answers and lost eight. It gained three useful answers and lost two.

Changing the voice to Phonon with ordinary wording gained nine timely answers and lost one. The number of useful answers gained and lost was one and two. With short values the voice change gained seven timely and lost one, with three gains and one loss in usefulness. Under ordinary wording the typical paired gain from changing the voice was just 33 ms. The medians across arms moved more than the median within matched requests. The rendered speech, wording, recognition and network timing can all vary across repeats.

Each of the next four columns shows **useful replies / useful in time** and then median and p95 in milliseconds. Each cell covers ten attempts. The [first set](values-1-1/turns.json) and [second set](values-2-1/turns.json) contain every judgment, sample timing and received transcription.

| Script and framework | Flash ordinary | Flash short | Phonon ordinary | Phonon short |
| --- | --- | --- | --- | --- |
| Karen, LiveKit | 10 / 1 · 999, 1,102 | 10 / 0 · 967, 1,392 | 9 / 0 · 902, 1,097 | 10 / 3 · 586, 1,099 |
| Karen, Pipecat | 10 / 0 · 965, 1,297 | 9 / 1 · 737, 1,091 | 10 / 5 · 763, 1,092 | 9 / 1 · 651, 1,094 |
| Rishi, LiveKit | 9 / 0 · 834, 1,595 | 9 / 0 · 1,081, 1,347 | 10 / 2 · 578, 1,133 | 9 / 1 · 929, 1,136 |
| Rishi, Pipecat | 9 / 1 · 812, 1,280 | 8 / 0 · 743, 1,430 | 8 / 3 · 785, 1,121 | 10 / 2 · 565, 1,113 |

### Why correct answers still arrived late

Only **31 of 160** matching draft requests started before nominal speech end. The first token arrived by +500 ms on 115. The permission event arrived by then on 107. These counts overlap. Neither event means the opening is ready or safe to send. The median waits for a uniquely matched first block were 192–193 ms with Flash and 20–21 ms with Phonon. Of the 129 useful late returns, 74 last waited for prepared audio, 39 for a hold and 13 for permission. Three had no unambiguous last prerequisite. The wait for audio includes any earlier delay obtaining the text. A faster voice cannot recover time already lost to the final reading or a correction.

[Karen diagnostics](values-1-1/diagnostics/outcomes.csv) · [Rishi diagnostics](values-2-1/diagnostics/outcomes.csv) · [Separate work-saving replay](../development/frugal/README.md)

### Recognition, memory and the spoken words

* All eight arms and workers honored the mid-request change of kite type on the question about tracing. All eight later supplied the new total for rods. One earlier answer unnecessarily questioned the specified type after “kites” became “pies.” One return repeated the workshop name. A third sounded like “for the flying line” where the generated text said “before the flying line.” The listener could no longer establish the required order.
* On the broadcast shift, seven of eight primary readings heard “pain” for “Pine.” All eight local streams showed “Pine” at least once. Seven answers still gave the right cable. Four questions later only two chose the right drive. The others asked again, denied knowing the booth or gave multiple mappings. An earlier assistant answer alone cannot confirm the caller’s choice. See the [follow-up study](../memory/PROTOCOL.md).
* The explanation requests about sail material and headphones were complete in all 16 replies. No judged failure was assigned to a dropped quantity unit. The listeners also reported an unclear name and a repetition. Two clips contained several extra syllables between a question and its choices. The independent transcripts mostly omitted those sounds. The caller recording decides these cases.

### Requests and costs

Each route used an estimated $0.16 of Deepgram for recognition. The return-track review of all recordings added $0.64 of Deepgram outside these call windows. Financial estimates exclude hardware and energy. The local voice sends no text to ElevenLabs. Independent [Flash](../development/flash-pauses/PROTOCOL.md) and [Phonon](../development/phonon-sampling/PROTOCOL.md) checks test fidelity on isolated phrases. Units below track worker submission and release, not billing or a guarantee that every syllable played.

| Route | Drafts | Submitted / released units | OpenAI | ElevenLabs | Whole call windows |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flash ordinary | 245 | 2,481 / 2,307 | $0.017852 | $0.446580 | $0.624432 |
| Flash short | 236 | 2,597 / 2,067 | $0.019635 | $0.467460 | $0.647095 |
| Phonon ordinary | 245 | 2,928 / 2,303 | $0.017911 | $0 | $0.177911 |
| Phonon short | 246 | 2,422 / 1,979 | $0.020507 | $0 | $0.180507 |

The shorter Flash responses used fewer released characters and **more submitted characters**. Counting only released work would have reversed the cost conclusion. Total estimated spending including transcription was $2.269945. There were 972 answer starts and 196 intent requests. Repeated wording across drafts does not prove a prepared voice was reused.
