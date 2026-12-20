# Independent decision rules

Recorded 19 December 2026 during development, before any call to either independent sample. This specifies conservative handling of the uncertain cases in the [plan](PROTOCOL.md) (SHA-256 `148044aaf3016abb520dc3da108b62681d3cb686c4a36419febfd6492aa67a1d`). It leaves the original plan, human annotations, samples, order seed, thresholds, arms and scoring criteria intact.

## Before a call

* Require exactly 24 distinct waveform digests per source, with no audio in common. Require 24 different source speaker IDs and 24 documents for the primary set. Bind the complete reviewer-only reference file, timing intervals and annotated manifest by digest in the controller. The second set checks executable, source archive and shared strategy identities against the first schedule.
* Freeze the compiled application, workers, evaluator and explicit Chromium headless shell and LiveKit server hashes. Each worker receives only microphone input, its ordinary settings and the original optional notes. The controller never sends scoring rules, reference spans, clip durations, marks or expected transcripts.
* Private work, including a possible intent classification, may run in the background. The confirmed arm holds the first **answer** generation and audio until permission. Count classification and answer starts separately where supported. In the early arm manual ending is possible and voice preparation is gated by permission. In the private arm the primary end remains native. All five development policies have distinct combinations of these switches.

## Eligibility

* Include every scheduled offer. No replacement calls. Preserve failed and incomplete recordings. A provider retry remains in the original time and cost window and earns no primary hit. A request rejected before dispatch has no provider attempt. Keep the successful recovery visible.
* Require a single primary final, one completed answer, an actual release, a verified return recording and review. Several spoken phrases in one answer can be valid. Repetitions and stale output fail review. Silence, any split or duplicate answer, early starts, pipeline errors and an uncertain alignment fail. These rules apply to isolated independent questions. Separately measure interruptions and listener acknowledgments in development dialogues.
* Require normalized waveform correlation of at least 0.98 at the independently located whole clip and last half-second. Record the offset between those matches. Keep the existing discontinuity rule. Use integer sample gaps at the decision boundary.
* The independent **primary rate** uses the full annotated interval. Both the earliest and latest plausible speech end must produce a nonnegative start strictly under 500 ms. The center-only result, original detector end and louder return threshold are separate sensitivity checks. A clear answer with valid nonnegative timing can still be useful while late. A clear late answer cannot increase the primary rate.
* Reconstruct the listening packet from recordings at scoring. Check hashes and match all evidence fields to the original, including the caller's words, notes and reference. The secondary listener reviews all calls for the preselected five independent units. Both reviewers must accept each disputed criterion.
* Retain shared ledger windows for inspection. Certify per-arm cost only when all offers reconcile to call-specific posted amounts plus outstanding reservations. An uncertain window, failed setup without receipts or missing worker ledger makes the arm's verified cost unknown. The historical comparator lacks the new reservation log. Report its global estimates separately. All ledger values are local, conservative estimates.

These decisions do not alter the frozen historical tables or turn a development replay into an independent test.
