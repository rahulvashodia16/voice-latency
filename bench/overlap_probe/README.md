# Offline acoustic overlap probe

This benchmark compares a local FP32 streaming model, a NumPy falling-hum screen and their intersection. It has no call, playout or transcript authority. Adding the package does not register a worker or change live behavior.

## Dependencies

Use Python 3.12, NumPy, ONNX Runtime with CPU execution and the project's existing `workers.turn_policy.Floor`. The AMI replay also uses SoundFile. The package expects the pinned [Pipecat backchannel model](https://huggingface.co/pipecat-ai/backchannel-detector/tree/4896f4774cdf1a9c5b581b0cd4a0c4000e8bb854) under `.local/models/overlap/`. Only `model.json` and `backchannel-fp32.onnx` are consumed. The loader verifies both hashes. No model, corpus, transcript, token or service credential is part of this patch.

For the optional human-speech benchmark use the corrected PCM16 export from the project's `bench/ami_actions.py` and the corresponding [AMI public annotation archive](https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip). The four-shard input manifest and each FLAC are checked before use. Regenerating PCM from float WAV requires scaling to signed PCM16. Directly reading normalized float WAV as int16 can collapse voice to single-unit values. The preflight stops a silent or systematically rounded export before creating a model session. Quiet clips remain in the denominator.

## Run from the project root

```sh
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 NUMEXPR_NUM_THREADS=1
P=workers/pipecat/.venv/bin/python
nice -n 17 "$P" -m unittest -v bench.overlap_probe.test_candidate bench.overlap_probe.test_health
D=.local/work/corpus/ami-pcm16
O=.local/work/overlap-review
mkdir -p "$O"
nice -n 17 "$P" -m bench.overlap_probe.ami_eval "$D" "$O/scores.csv"
nice -n 17 "$P" -m bench.overlap_probe.ami_summary "$D/labels.json" .local/work/corpus/ami/manual.zip "$O/scores.csv" "$O"
```

The last command makes aggregate tables. The optional `--local-text` flag also creates a private phrase table. Keep score, text and audio files local. The package does not download or upload data.

## Decision contract

Create one `detector.Session` per process and a new `candidate.Probe` per independent call. Observe 10 ms of 16 kHz mono signed PCM and the corresponding result of `Floor.push`. Pass the actual audibility at capture time. Use the microphone sample clock for all times. The model processes only completed 40 ms chunks and all recurrent state is local to the call.

In a shadow replay, supply the primary turn index, offset-corrected audio coverage and the time when the same output entered a real reversible hold. Missing, stale and mismatched evidence cannot authorize a resume. `begin()` registers a valid candidate for comparison. `admissible` reports whether the early screen has survived so far. An explicit veto, loss of authorization or resumed turn cancels the probe. Record `finish()` once on the matching primary final, before the original hold expires. A field named `joint` gives the bounded proposal. Other fields are comparisons only. Continue handling the user's unmodified turn normally in shadow mode.

For simulated AMI events the clip starts 200 ms into the call. Start coverage follows 140 ms later. The end window is 190 ms after the untrimmed clip rounded up to 10 ms. Both arrive after another 80 ms rounded up to 20 ms. The label join occurs after all 2,363 decisions. Only AMI act 1 is a positive target, stricter than a detector that scores assessments as listener feedback. See the separate source report for scope, failure rates and why safety cannot be inferred from these isolated clips.
