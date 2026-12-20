# Can the source check protect a real follow-up?

Our [text screen](README.md) had the gap marked in the correct place. Here the agent has to detect a loss from microphone audio, handle what it cannot recover, answer the next request and speak the answer in a recorded call. The two new scripts precede the measurements. An independent writer supplied them without seeing the system, earlier prompts or results.

## Conditions

Use the current assisted worker with regional English Flux, private v2 blank-only retry, Luna Standard, Flash, high eagerness, isolated PCM in Chromium and default safety holds. Both arms use `--clarify-missed`. A repeat question is always a missed response on its own turn. Keep the same timing rules and acoustic checks on all turns.

* **ask** marks the gap and uses ordinary generation.
* **verified** additionally enables `--verify-missed`. When a gap is still in recent history, defer the answer request until primary selection and permission. Require one complete Sol Fast plan and check its quotations and source roles locally. Keep the plan and all partial text private. Use only the spoken parts of a valid plan. Never request another unchecked answer on failure. Check current ownership again on the way to the speaker. Ordinary turns before a loss still use Luna. Intent classification remains separate from answer generation. If a disputed hearing or interruption is present, the policy retains that information. A suggested alternative cannot be cited as a caller quotation.

No new statement is injected as a remembered choice. The policy cannot infer a loss it never detected. Its success depends on actual recognition and dialogue history. All arms keep the normal correction and delivery constraints. Do not change thresholds between scripts.

## Two fresh conversations

Use the [caller builder](../../../../bench/verified_calls.py). The second request in each recording transmits only 75 ms of a change after a 310 ms pause. The later requests test current and past choices, a mixed request, facts, an explicit update, an intact correction after 430 ms, follow-up and unavailable information. Only the audio and initial notes reach the worker. The caller follows the same recording sequence whether or not the assistant asks for repetition.

| Caller | Writer's file SHA-256 | Microphone manifest SHA-256 | Listening criteria SHA-256 |
| --- | --- | --- | --- |
| Karen | `ca2dc4c99e12da43ae728a185dbd7428ecccb91aa2ad451bf9bbd2b4353e72ab` | `3052a450aa834534d342199be9173853418ef8ba93bb174f4b899d11baa8cdcf` | `afa07fbffdd674003f6902c9e04b4e46869a861a66e2f3aa87fe5819074133da` |
| Rishi | `0c0eff525f21b42e688b89a4f8ba2b27d61231fe5d6ce8c78410deea273e7043` | `8a7306d4451f5b753a5d2062f760f7eaa4f0962a61ea9c5c1fee7bca51d5ced2` | `4f9262154d741dda2f90a347afd17c2a4f97075ab2c7da7c07d5a12d095fdedf` |

Cross both frameworks with both arms, ten requests each, 80 offers in total. Schedule via `bench.paired` with seed 64102. Use ask then verified as the arm list for Karen, reversed for Rishi. Record all outcomes including failed setup or no detected loss. Shuffle each set under opaque identifiers. Require an independent transcription and blinded AI listening to audio from the caller track with supplied questions, notes and criteria. No generated text, method name, framework or time goes to the reviewer.

## Analysis

The [adjudicator](../../../../bench/verified_review.py) retains the standard [eligibility checks](../../PROTOCOL.md) for a development dialogue. It additionally excludes credit on intentionally lost requests and recovery prompts, even for a helpful clarification. The next question may legitimately need a clarification. Report utility of the follow-ups, correction errors, safety, premature speech, half-second successes on all offers, latency distribution, failure causes, gap and check activity, unsupported current choices and estimated provider use. Inspect private-plan errors and any release without authority. The clock within the private plan starts at its first token and thus omits the request wait.

Use the assigned condition for all comparisons. Subsets where a gap was detected are diagnostic only. Two scripted conversations cannot establish reliability, recognition across accents or an improvement on unprompted human questions. Keep this policy opt-in unless subsequent independent evidence supports changing that decision.
