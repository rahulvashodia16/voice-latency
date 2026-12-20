# Does the ambiguity instruction carry over to speech?

This development check follows the separate [48-item written-answer comparison](../hearing-policy.csv). A different writer made a six-question conversation, without inspecting earlier material, answers or implementation. It includes a real choice between similar sounds and cases where asking would be unnecessary. The questions can be judged individually. The worker receives microphone samples and the same single paragraph of notes in each conversation, with empty history initially. It receives no scoring instructions or reference answers.

* Conversation SHA-256 `c8f68b52418c9b9751b3603a81bb52510885ceff357981326d8156c5bb88ddff`.
* Criteria SHA-256 `594e1a0aedfbff8a1e824af0471a38c789dc1cef37b6fee2ad743b135837faa0`.
* [Rendering](../../../bench/prospective.py) uses macOS Daniel at 158 words per minute. Listen for faulty synthesis before admission. Preserve the unedited waveform and detector marks.

## Calls

Use the browser microphone with isolated input and PCM, high eagerness, both frameworks, regional Flux English, v2 preview with blank-only retry and Flash speech. Both strategies can write and prepare voice privately and can request an earlier endpoint. The **clarify** arm changes only the [general instructions tested in writing](../../../bench/hearing_policy.py). Neither strategy uses a vocabulary file, bracketed name resolution or joined prefixes. The worker can still observe a competing word from its ordinary recognition stream. It may not receive the spelling it would need to make a distinction.

Run one blocked comparison with Luna Standard, then another with Sol Fast, reversing the input arm list and using seed 64102 each time. That gives 2 profiles × 2 policies × 2 workers × 6 questions = 48 offered turns. Each call uses a single model for writing. Keep every attempted call, including any setup failure or retry. Between-model timing is subject to changes in load or service conditions. Do not infer a population advantage from a single repeated synthetic voice or pool these observations with the independent studies.

## Decision

A blinded AI listener hears all returned audio, using only the question, call notes, criterion and independent second transcript. Require a useful correct opening, complete answer and no unsupported speech or misleading action. A needed distinction has to work aloud. An unnecessary question, a guess between consequential alternatives, a wrong part or a correction not honored fails. Report splits, revisions, interrupted or missing answers separately. Use the stereo gap, ≥0 and strictly <500 ms, with the [standard sensitivity checks](../PROTOCOL.md). The primary purpose is to look for losses as well as gains. Keep this option off by default.

