# When the recognizers miss letters inside a phrase

**Leave both proposed signals out of the live path.** Regional English Flux contained the intended letter sequence in 19 of 24 targets. Its five misses also lacked that sequence in the final private reading available at selection. Neither the note-matching rule nor the separate acoustic comparison recovered one. The controls include a warning against automatic substitution. On one recording the primary correctly heard “seedy rye” while the private reader produced “CD rye”.

[Plan](PROTOCOL.md) · [Questions and notes](cases.json) · [Every selection](evidence/items.csv) · [Results](evidence/summary.csv) · [Stream health](evidence/streams.csv) · [Acoustic decisions](ctc/items.csv) · [Code archive](methods.zip)

## What we heard

Six streams carried 72 synthetic requests. Two voices spoke the same 12 triples. Every selection had one endpoint and one corresponding pause. The unmarked audio digests matched across all blocks. Peak sender slip was 13.767 ms. The local preview came online during the first request in each block. The $0.24 local estimate covers Deepgram. There were no OpenAI or ElevenLabs calls for this screen.

| Voice | Targets with intended letters | Target edits / words | Similar-sounding controls, edits / words | Unrelated controls, edits / words |
| --- | ---: | ---: | ---: | ---: |
| Karen | 11/12 | 3/118 | 3/101 | 0/95 |
| Rishi | 8/12 | 6/118 | 4/101 | 0/95 |

We listened to all five target opportunities and four other disputed recordings. The end of “each” runs into “RV”, and “the IC” sounds joined. The synthetic readings of AI, IT and PSA are particularly uncertain. IT resembles the ordinary word “it”, and PSA sounds like a single syllable. There is no clean way to attribute all five misses to the recognizer. We kept the intended labels, including those cases. The controls also contain ambiguity between Thai tea and Tahiti. In the one off-target note suggestion the alternate word “paddles” fits the recording where the primary gave “pedals”. It remains in the separate other-term category fixed by the [scoring code](../../../../bench/letter_probe.py).

## Would an independent acoustic comparison help?

A second offline test used [quantized Wav2Vec2](https://huggingface.co/Xenova/wav2vec2-base-960h/tree/a19f851b3d42865797e410752b4c570c871e4825) and a [pronunciation dictionary](https://github.com/cmusphinx/cmudict/tree/74790861f652b15e4ac49015a90074ad62a27690). The method compared plausible alternatives against the current reading and the possible text between fixed outside words. The evaluator used only the microphone prefix received by selection, including leading quiet, the current transcript, the notes and chronological private readings at selection. Individual preview timestamps are unavailable. The rule had no authority to rewrite a transcript. We froze predictions before grading against the intended letters.

Seventeen requests stopped at quantity or correction checks. The model ran on 55. Of those, 34 produced no comparison and 21 produced no acceptable alternative. Only two of the five missing sequences had a candidate containing the intended letters. Some alternatives beat the exact primary string, but the largest share among possible readings of those spans was 4.48%. The method required a majority. It proposed nothing on targets or controls. That makes it unsuitable for recovery. The first evaluation with setup took 550 ms. Subsequent model runs took a median 164 ms in total, p95 212 ms. These costs would be substantial if spent after selection.

[Contrasts](ctc/comparisons.csv) · [Abstention reasons](ctc/reasons.csv) · [Timing](ctc/timing.csv) · [Matched totals](ctc/summary.csv) · [First seal](evidence/receipts.json) · [Second seal](ctc/receipts.json)

The [method archive](methods.zip) contains the collector, frozen rules, scorer and synthetic tests. It omits vendor weights, the dictionary and the private recordings. The acoustic rule digest is `3b9d333f04411e2671c4bb815602da044fdd3dd78698b7b4eea957e0730eb7cd` and the saved inference file digest is `f97bc90505784cd34280b2c51dc22fa32f68430a268edf6f4cacf8d31957f40c`. Neither study includes a generated reply or measures time to the caller.
