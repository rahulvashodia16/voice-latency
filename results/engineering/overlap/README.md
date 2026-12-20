# Can a pause safely turn back into playback?

**Keep the acoustic classifier offline.** The broad detector would have resumed agent speech over 252 of 1,360 protected human utterances. The strict combination reduced that count to two and missed 984 of 1,003 labeled acknowledgments. Neither result warrants automatic resumption.

## Human headset recordings

We joined the public [AMI headset test audio](https://huggingface.co/datasets/edinburghcstr/ami/tree/46f28f2503e2ec48f8867a84eef356c70476beab/ihm) to [manual dialogue acts](https://groups.inf.ed.ac.uk/ami/corpus/annotation.shtml) using meeting, speaker and both word boundaries at millisecond resolution. The [selection program](../../../bench/ami_actions.py) considered 12,643 snippets, excluded 6,402 outside 150–1,500 ms and excluded 3,878 without an exact labeled match. The remaining 2,363 snippets come from 12 speakers. Every act other than a labeled backchannel counts as protected. Overlap is simulated. We do not know that the speaker intended to interrupt an agent. The audio remained local. Credit goes to the AMI Meeting Corpus under [CC BY 4.0](https://groups.inf.ed.ac.uk/ami/corpus/license.shtml).

An initial conversion mistakenly read normalized floating-point WAVs directly as integers, leaving 2,273 silent clips. We excluded that invalid **export** in full, fixed scaling, checked all 65,536 signed PCM16 values, then reran the entire selection without changing the classifier. The corrected median peak was 1,777 PCM units. A signal check now rejects systematically silent exports. We included every quiet clip in the repaired export.

| Utterances | Count | Reached final scoring | Model at 0.70 | Model at 0.85 | Nasal sound and quiet tail | Strict joint gate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Labeled acknowledgments | 1,003 | 828 | 546 | 357 | 26 | 19 |
| All other speech | 1,360 | 647 | 252 | 108 | 6 | 2 |
| Requests for information | 95 | 24 | 2 | 0 | 0 | 0 |
| Suggestions and offers | 65 | 16 | 5 | 3 | 0 | 0 |

The last two rows are subsets of other speech. The last four columns count decisions to continue playback. Counts use all selected snippets. Failure to obtain a usable decision defaults to **no** resumption. The strict gate made both errors on expressions of assessment. One speaker accounted for 14 of its 19 successful resumes. Of 90 protected utterances temporarily admitted, the median added wait was 320 ms and the p95 was 662 ms. No example carried the formal negative-act label. A separate word-based negation slice contained 92 protected items. The broad detector erred five times on that slice. See [all group counts](ami_summary.csv).

## Synthetic stress test

After development on 560 clips, eight other system voices generated 1,232 utterances. Of 160 intended acknowledgment prompts, only 46 actually sounded nasal on independent listening. The remaining 1,186 were protected. No speaker or source recording crossed the development boundary. Some prompts with opposite intents produce identical trimmed sound. Audio alone cannot distinguish those labels.

| Path | Broad detector hits / 46 | Broad false resumes / 1,186 | Strict hits / 46 | Strict false resumes / 1,186 |
| --- | ---: | ---: | ---: | ---: |
| Unencoded | 18 | 222 | 7 | 0 |
| PCMU | 19 | 218 | 7 | 0 |
| Opus | 20 | 241 | 7 | 0 |
| PCMU then Opus | 20 | 247 | 7 | 0 |

Each codec reuses the same source. All seven strict hits came from a single synthetic voice. The [signal-only rule](hum_summary.csv) was also vulnerable to short questions. In separate delayed-continuation tests, it accepted 25 of 460 tails attenuated by 36 dB. The [joint rule](test_standard_summary.csv) checks the noise floor again before resumption. Some protected captures still incurred a pause.

## Reproduction and scope

The [offline runner and tests](../../../bench/overlap_probe/README.md) use the pinned [Pipecat backchannel detector](https://huggingface.co/pipecat-ai/backchannel-detector/tree/4896f4774cdf1a9c5b581b0cd4a0c4000e8bb854). In the headset experiment each clip receives 200 ms of preroll. The replay supplies a simulated start 140 ms after the clip begins and a final 190 ms after it ends, with an 80 ms delivery lag. No transcript, target label or future audio enters the running probe. The rule has no authority over actual output. The [live interruption study](../interruptions.csv) uses the stereo recording heard by the caller. Its two original artificial acknowledgment prompts are retained even though their renderings contain open vowels.

