# Waiting through a caller's pause

In 121 offline clips, **waiting longer after a substantial statement prevented five early local endpoints**. Four came from the same two scripts spoken in two voices. One came from an unedited synthetic conversation. Neither public split improved. In both recordings, the question sounded complete before the final words arrived.

| Direct recognizer | Early splits | Final median | Final p95 | Delayed out of 107 initially unsplit | Word edits / 1,130 |
|---|---:|---:|---:|---:|---:|
| Existing waits | 14 | 272 ms | 583 ms | — | 41 |
| Reviewed statements | 9 | 272 ms | 743 ms | 5 | 38 |
| Smart Turn veto | 10 | 282 ms | 1,019 ms | 16 | 41 |

The reviewed option raises the 560 ms minimum to 720 ms only for a current grammar-checked statement without a positive direct-request classification, at least three recognized words and at least 1,000 ms of 32 ms blocks with both voice and energy evidence. All five delayed unsplit clips waited another 160 ms. All already exceeded 500 ms. The guarded and unguarded streams matched for both baseline and deferral on all 121 clips. The extra check can only postpone an eligible endpoint.

The separate Smart Turn control asks Pipecat 1.18.0 for a completion probability once per stable proposal and gap, starting at 96 ms of received quiet. A score at or below 0.5 extends the minimum to 1,000 ms. It uses the official analyzer's latest eight seconds, left zero padding and normalized features. On the public splits the first eligible prefixes scored 0.988 and 0.952 complete. The [180 single-thread checks](inference.csv) took 34.53 ms median and 37.12 ms p95 wall time, including feature extraction.

These are **received-audio times**. Every nonempty local end is compared with the annotated final sound. Negative times mean early. The final statistic uses the last nonnegative end. Split means multiple nonempty ends. None of the 121 clips lacked a final. Speaker output, network delay, provider endpoints, reply quality and CPU scheduling are outside this measurement. The public groups share a source, and the clean and noisy challenges share speech. Treat these as development observations.

In [95 extra short prompts](short.csv), blanket statement deferral changed 48 of 48 decoded commands and 42 of 43 decoded negations. Requiring three recognized words reduced those to zero and three. The reviewed option changed zero and one. A short vocal negation was expanded into a multiword transcript. Four prompts yielded no nonempty baseline end. The three probability columns use the reference mark plus controlled elapsed time, separate from the runtime gate.

## Reproduce from the project root

The [summary](summary.json) and [per-clip observations](turns.csv) can be checked with standard Python 3.11 or later. Digests cover these files, the short controls and inference timings. The [provenance record](provenance.json) identifies source manifests, local programs, model weights and package versions.

```sh
python3 -m bench.turn_delay_report results/engineering/turn-delay
```

For a new replay use the project's two Python 3.12 environments, local Parakeet files, native grammar helper and installed macOS voices. [Caller provenance](../../../bench/callers/README.md) covers the 31 public recordings and unedited continuation. The [24 direct requests](../../../bench/callers/requests-plan.md) share the public corpus. The other inputs are scripted development speech. If the generated input folders are absent, build the missing ones in these locations.

```sh
.venv/bin/python -m bench.challenges runs/inputs/challenge-1 --voice Rishi
.venv/bin/python -m bench.challenges runs/inputs/challenge-2 --voice Daniel
.venv/bin/python -m bench.name_calls runs/inputs/name-pairs-01
```

Use fresh output directories. The short-clip generator reconstructs the command and negation subset of the five-voice developer set. Existing short WAVs can be passed directly. Voice versions and numerical libraries can change regenerated waveforms. Compare clip SHA-256 values before attributing any difference to the detector.

```sh
PY=workers/pipecat/.venv/bin/python
nice -n 19 "$PY" -B -m bench.turn_delay_replay runs/short-dev --make-short
nice -n 19 "$PY" -B -m bench.turn_delay_replay runs/turn-delay --short-dir runs/short-dev
python3 -m bench.turn_delay_report runs/turn-delay
```

The evaluator adds 400 ms before each clip and 2 s after it, follows [the recognition sender](../../../bench/recognition.py) for main-clip resampling and quantization, and gives the recognizer only 16 kHz mono PCM. It compares the original generator with a private no-op timing tap on every clip. The tap changes only a pending delay for the Smart Turn and short ablations. The normal baseline and reviewed paths invoke the worker directly. Marks, file names and labels stay outside decision code. Timing samples will vary with load.

## Complete questions that acquire another clause

We kept identical recordings of the opening words, played them alone and spliced a continuation after 400, 640 or 900 ms of quiet. [Builder](../../../bench/question_pairs.py) · [Offline replay](../../../bench/question_risk.py) · [All observations](prefix-risk-01.csv)

| Test | Existing guarded wait | Syntax hold | Syntax and audio hold |
| --- | ---: | ---: | ---: |
| Legitimate stand-alone questions delayed | 0/48 | 29/48 | 13/48 |
| Early ends at 400 ms | 45/48 | 16/48 | 32/48 |
| Early ends at 640 ms | 48/48 | 19/48 | 35/48 |
| Early ends at 900 ms | 48/48 | 48/48 | 48/48 |
| Early ends in the earlier 121 clips | 9/121 | 8/121 | 8/121 |

The syntax check looks for an incomplete object in a short question and waits at least 720 ms. The audio variant also requires a low completion probability. Either would have fixed just one of the earlier 121 clips. Both remain offline. Before the sound diverges there is no acoustic evidence that distinguishes a stand-alone recording from its exact prefix in the longer version. A live agent needs to accept some uncertainty and allow corrections.
