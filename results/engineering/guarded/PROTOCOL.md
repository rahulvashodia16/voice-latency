# Checking the last word before requesting an early end

Two repeated development calls use the ten-turn garden conversation from the [challenge renderer](../../../bench/challenges.py). Use the clean versions, macOS Rishi and Daniel, at 16 kHz with 640 ms within-turn pauses. Both include changes of day, a service animal exception and a spoken code correction. This material has been used for other tests. It cannot support a release by itself.

* Challenge 1 input SHA-256 `2bafc5cb1d693dc88dedc78d830ece81661a94eb649960b4c3f466729e80a7ce`
* Challenge 2 input SHA-256 `7eae100a2782c747ab49811261895dd307dbe586b669500c02c32d8b980fa275`

Use a blocked order with seed 64102 for each voice. Each question goes to LiveKit and Pipecat in a continuous conversation under both strategies. Keep the same regional Flux primary, v2 preview with blank-only retry, Luna Standard, Flash voice, browser PCM, high eagerness and isolated input. **Combined** uses the current manual-end decision. **Guarded** can only defer a manual request when the latest primary update lacks sufficient alignment with the most recent sound. The [rule](../../../workers/end_guard.py) and [earlier replay](../development/early-end/README.md) describe the development choices. No private forecast or extra request can authorize a release.

Retain all eight calls and all 80 offered turns, including failures. Report the number of deferrals, actual manual requests, continuations, multiple ends, losses and gains in correct answers, early and stale audio, caller sample gaps, charged submissions and adverse effects. Use the blinded listening procedure including an independent return transcript and the original held-back grading notes. Keep correct and timely success distinct from a gross start. A slower correction can be informative even when it misses the deadline. Keep this experiment off by default. No result here modifies an existing independent score.
