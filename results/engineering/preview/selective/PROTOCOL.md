# Can a completed reading tell the private decoder when to keep context?

The [previous fixed-reset test](../boundary/README.md) recovered parts of longer requests at 560 ms but mixed all twelve independent pairs at a gap of 320 ms. This is a follow-up on those same development recordings. It cannot validate the rule on new speech.

[Driver](../../../../bench/preview_selective.py) · [Synthetic checks](../../../../tests/test_preview_selective.py) · [Earlier method and scoring](../boundary/PROTOCOL.md)

## Comparison fixed before inference

Run both settings again on the same two clean challenge manifests, in the same block order as the earlier study. Compare 176 ms against a selective extension to 560 ms. Use identical unmarked 16 kHz mono PCM16 with 20 ms paced writes and 32 ms native frames. Each of eight blocks starts a new v2 process with three decoder threads, ordinary private snapshots, 128 ms right padding, selective blank retry and the same Silero voice activity detector. Each of the two orders and two recordings contributes six intact requests plus three independent pairs at each of 96, 320 and 704 ms. Count all 60 paired occurrences, including silence and misses. The control uses the earlier 176 ms worker unchanged.

Only the arm and the continuous microphone stream go to the child. It receives no labels, case boundaries, answers, transcripts or grading rules. The extension only affects the private reader’s acoustic window. There is no provider, speech authorization, prompt selection, synthesis or playout here.

## One opportunity to extend

* At the first ordinary reset, require the latest decoder job in this VAD segment to be a **completed quiet or confirmation snapshot**. A newer job immediately invalidates previous evidence. No older reading can stand in for a pending or empty result. Its captured sample must include the most recent speech according to the reader’s quiet counter. At most 450 ms may have elapsed on either the received-sample clock or the monotonic clock since the corresponding frame arrived.
* Consider a single, period-terminated statement or an unfinished phrase according to the existing [completion rule](../../../../workers/turn_policy.py). Require at least four nonempty tokens and at most 800 characters. Reject a question or exclamation mark, an interrogative start, a line break or an internal period followed by a space. Reject direct requests. The [grammar helper](../../../../workers/grammar.py) checks the first four lexical tags. Require a noun or pronoun then a verb, with at most one intervening adverb, or a determiner or adjective then a noun then a verb. A leading action, unknown tag or missing affirmative parse cannot extend.
* The decoder publishes ordinary output first, then runs the local syntax query outside both queue and reader locks. It may delay **later decodes**. The microphone does not wait for it. The original helper has a 35 ms response timeout and returns no tags on failure. Any unavailable snapshot or tag at the decision point preserves the ordinary 176 ms reset. No extra snapshots are requested.
* An accepted extension lasts until resumed acoustic activity or the first native tick reaching 560 ms of received quiet. A resumption uses up this segment’s extension. The next pause in that segment cannot prolong it. A fresh segment clears all authority. Neither actual time spent tagging nor later words can retroactively change a decision.

A statement can itself be a request, and speech recognition can mispunctuate a question. Imperative and indirect commands can be misclassified. This screen can reveal harm and cannot establish that none remains.

## Required evidence

Use the [fixed fixture generation, paired scoring and timing health checks](../boundary/PROTOCOL.md). Inspect per-case decisions, the two playback orders and the two recordings separately. Preserve exact claims about whole sequences, terminal words, stricter worker identity, early or +120 ms availability and mixed anchors. The speech-end mark is for retrospective scoring only. Calculate sender age from the recorded write trace **after** the block, independent of what the reader could know. Report blocked or late parsing, extensions ending by resumption versus expiration, startup, CPU, host load, packet slips and drops. The extra subprocess CPU field includes parser startup and shutdown. The existing 160 ms start and 450 ms partial receipt filters still apply.

The extension merits another development test only if it increases intact whole-request matches by +120 ms, without removing an intact match, increasing mixed updates or losing a clean pair at any gap. Require no new shared segment at the 320 ms gap, no newly lost final exact matches on independent requests and no extension with a sender age over 450 ms. Flag any block with a full-packet timing slip or freshness drop. These diagnostics cannot establish an audible success, production safety or a population estimate.

## Reproduction on this Mac

The [driver](../../../../bench/preview_selective.py) verifies the pinned baseline, recognizer, grammar source and local Swift executable. The method archive records the selected overlay and scoring sources before playback. Only the two pinned decoder functions are instrumented in the candidate process. The parent reuses the boundary scheduler and scorer in an isolated module. It rechecks stream digests, frame clocks, arm order and every extension against the native segment and observed snapshot. A failure leaves the original incomplete directory intact. Use a new private path for any subsequent attempt.

~~~sh
umask 077
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
caffeinate -is .venv/bin/python -B -u -m bench.preview_selective .local/work/selective-01
~~~

Keep the raw observations and recognised text private. The resulting files are `plan.json`, `methods.zip`, `blocks.csv`, `cases.csv`, `paired.csv`, `summary.csv`, `decisions.csv`, `observed.jsonl` and `worker.log`. Only completed, verified results should be summarized. `cases.csv` includes the final private transcript, whereas `decisions.csv` omits the text and tags.
