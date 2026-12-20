# Two independent hearing problems in one question

The [earlier speech check](../clarification/README.md) exposed a failure when a common word was uncertain and two proper names also sounded alike. The worker could supply the model with one of these clues. The second clue could disappear. This study tests explicit name ambiguity with an independent secondary word disagreement. It is a development comparison. It cannot change the two human studies or demonstrate an advantage for every language or call.

## Candidate and control

* **Clarify** uses the revised instruction with ordinary recognition evidence.
* **Hearing** uses the same instruction and enables the optional name resolver. Where permitted, the model sees a single bracketed contrast of names recorded in the call notes. It can retain a different, unrelated uncertain word from the ordinary preview in the same question. It cannot replace the caller’s actual transcript, supply a name missing from the notes, or assume the primary spelling when two sound the same. An explicit spelling, a duplicate name, a third possible spelling or a conflict at the name itself prevents creating a second contrast. This tests the whole name-resolution path. It cannot isolate the effect of the second clue alone.

Use **Sol Fast for both** so the base answer model and the dispute profile match. The optional name contrast waits for selection and permission. Do not force any private generation for that route. Expect an additional delay. Intent checks use the ordinary shared profile. Omit developer vocabulary files, suggested answers, private joins, delayed HTTP recovery and recovery questions. Limit notes to a single unmodified paragraph per call. Use ordinary regional Flux, v2 blank-retry, Flash, browser microphone, isolated PCM, high eagerness, both workers, seed 64102. No model receives criteria, utterance boundaries, target words or a script.

## New calls and transfer

1. Collect one short **development repeat** on the six existing Daniel questions from the first study. Reverse the order of the arm list relative to the first new conversation. Keep every turn, including errors. This known example tests the specific failure mechanism.
2. A separate writer prepared two unfamiliar ten-question dialogues with different settings, labels and questions without seeing the implementation, prompts or earlier scores. I requested two labels with the same pronunciation, an answer identical for both labels, a consequential choice, a spelling correction, memory, a pause, numbers and an unavailable action. The writer supplied the facts and answer criteria. Preserve both dialogues regardless of dictionary coverage or prior errors. On the second dialogue reverse the arm list. Use the [renderer](../../../bench/prospective.py), Karen then Rishi, 158 words per minute and a 500 ms within-turn pause. Keep the prewritten criteria and ordinary notes unchanged.
3. Score the known 24 offers and the new 80 separately. Use the [usual return timing](../PROTOCOL.md) and blinded audio listening for substantive opening, all parts and safety. Clarification counts only if the caller really must distinguish the answers and the question is intelligible aloud. Report losses, full end-to-end caller delays, zero or early replies, repeated audio, manual splits, delays from escalation, ledger estimates and sensitivity at ±20 ms. Keep spoken corrections and pauses in the record. No claim of production safety or statistically independent turns.

The two script and review file hashes were fixed before rendering or inspecting the names. The check confirmed the expected data structure.

* Script SHA-256 `bf41b9d03973b9b60e62649636d516781cb8b7d6fbb0add35643a9b8ed87348e`
* Rubric SHA-256 `2f9a3324f1e21ba078a66828a5bf295ad996353cebbb145fc591c0fcb31690bc`
