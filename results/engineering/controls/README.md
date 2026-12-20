# When can the agent stop talking?

**Optional only.** The primary transcript can recognize a short instruction to pause. The acoustic shortcut can withdraw a single, currently audible answer. It cannot end the caller's question, supply a transcript, start speech or authorize a transaction. A rejection such as “no” sometimes answers a question, so it is handled separately in context. The model, [five phrases](../../../workers/controls.txt) and [text rules](../../../workers/spoken_controls.py) are explicit. No test label reaches a worker.

## Isolated human recordings

[Protocol](PROTOCOL.md) · [Every decision](human/decisions.csv) · [Summary and intervals](human/summary.csv) · [Exact repeats removed](human/unique-wav.csv) · [Hashes](human/evidence.json)

| Recording | Detected, linear PCM | Detected, PCMU round trip |
| --- | ---: | ---: |
| Stop | 313/411 (76.2%) | 265/411 (64.5%) |
| No | 0/405 | 0/405 |
| Eight other core words | 1/3,258 | 1/3,258 |
| Auxiliary words | 0/408 | 0/408 |
| Background | 0/408 | 0/408 |
| All negatives | 1/4,479 | 1/4,479 |

The false triggers were two different recordings, labeled “right” on linear audio and “up” on PCMU. Counting each of 156 stop recording IDs equally gave 77.8% (95% bootstrap range 72.2–82.8%) and 64.2% (57.8–70.4%). The same sound appears in multiple source rows. Keeping one of each byte-identical WAV leaves 4,769 recordings, including 393 stop utterances. Members of each group agreed on label, session and detection. Stop detection then measured 303/393 and 256/393. One false trigger remained in 4,376 other recordings per codec.

Every clip counts. The detector made at least one check on 386/411 and 381/411 stop clips. Detection required 750 and 720 ms median from the internal energy onset on successes. The real playout guard can start a temporary hold earlier. Offline replay waits for computation, while live recognition can arrive too late. This panel cannot estimate conversational false stops per hour.

Pete Warden and Google, [Speech Commands v0.02 test split](https://huggingface.co/datasets/google/speech_commands/tree/a751309c0fd613e8a5d30d77900f30e8b42bc2da/v0.02), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). We assigned opaque IDs and preserved every WAV. Telephone simulation downsamples to 8 kHz, applies μ-law encoding and decoding, and resamples to 16 kHz. No audio is included in the [export and verification scripts](human/panel-methods.zip). The test shard SHA-256 is `6446af16af8ef28423c57aac7ec0faf091905e2580afcaca5e7733188b6ee85a`.

## Overlap in the live pipeline

In [48 matched development trials](../short-interruptions.csv), three synthetic command recordings played on both frameworks over the browser and local SIP routes. Without spoken controls, old speech ended within 500 ms of caller onset in 1/12 cases. With the option on it ended in 9/12. Including late stops gives 2/12 and 10/12. A temporary gap followed by the old speech returning counts as a miss. On three matched listener sounds the explanation continued in 12/12 trials in each condition. The median gap remained about 1.16 s and often cut through a word. Headphones, real echo and natural simultaneous speakers remain untested.

In [16 follow-up trials](../recovery.csv) using four more generated voices, 14 stopped in time and delivered the new answer. One rejection let old speech return and one session failed before the interruption. The 15 available follow-ups were correct, all late. The [earlier answer](../recovery-commands.csv) and the replacement have separate audio judgments. These tests use a synchronized injected microphone and local telephone loopback.

The [first synthetic screen](synth/summary.csv), [additional voices](synth-extra/summary.csv) and [short samples](short/summary.csv) are development data. The [AMI experiments](../overlap/README.md) explain why a classified acknowledgment alone cannot safely resume interrupted agent speech. A [separate preview veto](../preview-control/README.md) mistook “we” for “wait” even after a second decode. It remains offline.

## Reproduce the isolated checks

Extract the scripts to `.local/work/hr-short-corpus` and follow the enclosed test-only build instructions. Run the [model installer](../../../scripts/spoken_controls.py) before the check. Both destination folders must be new.

```sh
workers/pipecat/.venv/bin/python -m bench.control_probe .local/work/hr-short-corpus/test commands runs/commands-reproduction
.venv/bin/python -m bench.control_report .local/work/hr-short-corpus/test runs/commands-reproduction runs/commands-score
```
