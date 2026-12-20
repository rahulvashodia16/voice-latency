# Can a short impact be ignored without missing a correction?

**Reject the filter.** In a paired microphone replay it would have suppressed nine requests to repeat after a short speech cut and three more in speech mixed with an impact. This was a test of the decision to offer recovery. It made no calls, produced no answers and never released the original pending answer.

[Study plan](evidence/plan.json) · [Results](evidence/report.json) · [Matched controls](evidence/paired.csv) · [All observations](evidence/detail.csv) · [Subgroups](evidence/summary.csv) · [Original method and run instructions](evidence/methods.zip) · [Data digests](evidence/sources.json) · [Output digests](evidence/complete.json)

## The decision and the cost of a mistake

In a [browser test](../README.md#speech-over-a-browser-call) clipped speech and unrelated noise both caused a question. We tested a narrow rule for staying silent on a likely isolated impact. Only an otherwise eligible request could be suppressed. The fixed rule requires a single short burst, a strong attack, a decaying tail and no strong periodic evidence. Unknown context or any other pattern preserves the request. A synthetic masked-speech counterexample was already known. The predeclared rejection condition was losing **any** eligible request after speech or a mixture.

Twenty-four distinct read sentences were paired with 24 household objects, then varied by level, bandwidth, duration and timing. We ran 2,976 microphone windows through the actual acoustic floor and selected methods from the pending-answer worker with a simulated clock. The decoder end was provided by the experiment. Each row shares the same worker state for the baseline and the candidate. No provider service, recognition accuracy or returned speech is being measured.

| Condition | Windows | Eligible before | Would keep | Would suppress |
| --- | ---: | ---: | ---: | ---: |
| Speech cuts | 864 | 636 | 627 | 9 |
| Object sounds, matched controls | 864 | 558 | 547 | 11 |
| Speech plus object sound | 192 | 192 | 189 | 3 |
| Same speech without object | 192 | 172 | 172 | 0 |
| Same object without speech | 192 | 192 | 184 | 8 |
| Source level and leading silence, speech | 48 | 0 | 0 | 0 |
| Source level and leading silence, objects | 48 | 7 | 7 | 0 |
| Varying timing, speech | 288 | 168 | 168 | 0 |
| Varying timing, objects | 288 | 168 | 168 | 0 |

Among the matched cuts, the 11 noise suppressions came from four objects. All nine missed speech cuts were 40 ms long, covering six sentence IDs. These are repeated observations of a small source set. The three lost mixtures involved one scissors sound. In **two** of them the quiet speech by itself qualified for recovery. All eight object-only suppressions in the mixture controls were repetitions of one lighter sound. Do not interpret these as eight independent successes.

## What the screen cannot establish

An energy threshold is an imperfect speech onset. Two estimates, at 1% and 10% of each source's strongest 5 ms block, disagreed by over 20 ms or reached the file boundary on 22 of the 25 speech files including the common preamble, and 15 of 24 objects. Several 40 ms cuts could be background before the first word. Both onset estimates for one rejected sentence agreed within 15 ms. All scheduled cuts stayed in the grades. No window was digitally empty, clipped or short. [Onset diagnostics](evidence/onsets.json)

The native-level rows are a warning about when the **baseline** gave up listening. In 44 of 48 native speech windows the simulated worker was already ready to commit before a veto. These trials preserved original leading silence. They offered no evidence that the new rule could distinguish an unmodified correction. The study assumes a known primary end, no further transcription, no other activity or backlog, and a working output sink. Developer scores cannot establish whether a request would actually help on a call.

The initial plan failed its preamble check **before its first observation**. The strongest centered 10 ms frame of the common source was only 83.41 PCM units RMS and the existing detector minimum was 85. We preserved the failed setup, normalized only the shared preamble to the same −18 dBFS reference used for the controlled cuts, added a test and locked a second plan. The selected sources, post-coverage treatments, worker thresholds, filter and schedule were identical. All 15 synthetic checks passed. The output tables were reproduced from the sealed observations and verified by digest. The method archive includes both versions of the changed files.

## Attribution

The speech clips are from Conneau, Ma and coauthors’ [FLEURS](https://arxiv.org/abs/2205.12446), [English US development split](https://huggingface.co/datasets/google/fleurs/tree/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data/en_us), 2022. See the [speech archive hashes](../../quantities/human/SOURCES.md). The non-speech clips are from Philipp Götz, Cagdas Tuna, Andreas Walther and Emanuël A. P. Habets, [AID v1.0](https://zenodo.org/records/6974033), 2022. Both sources use [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Preparation used the first channel, resampling where needed, cuts, gain changes, filtering, silence, mixtures and PCM16 quantization. The tables contain measurements. The source archives and raw audio are omitted.
