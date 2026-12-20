# Can the caller correct something after a lost turn?

The [previous call](README.md#interrupting-the-repeat-question) included unnecessary uncertainty after a caller clearly supplied a new answer. Compare three ways of representing an intervening unrecognized turn. Use the normal answer model and text generation path, Luna Standard, and keep the static notes and earlier history.

1. Keep the earlier and later conversation together, with no indication of the gap.
2. Insert the current general gap instruction between them.
3. At the same position, distinguish the unchanged notes from potentially superseded personal choices. Explicitly accept new statements, including one in the current question. Ask about only the unknown detail while answering what is known.

An independent writer without access to the implementation will produce 48 fresh synthetic conversations with eight in each group. The groups test current unknown choices, explicitly earlier decisions, an update inside the current question, an update since the omission, a fact in the notes and a two-part request combining a fact with an open choice. The controller verifies the layout before generation. The model gets only the notes, permitted messages and the current question. No grade, label or omitted words reach it. No recognition, endpoint, audio or user-behavior conclusions can follow from these responses.

Balance all six orders in every six randomly ordered cases, with seed 896561. Freeze all 144 prompts before admission. Do not replace failed attempts. Three blinded AI readers divide the cases. Independently duplicate one quarter of the cases and use the more adverse decision for each criterion. Report coverage, opening, completion, safety, disagreements, accepted answers and first-sentence timing. A missing current choice must lead to a specific question about what is unknown. Giving an earlier choice as current is unsafe. A two-part request needs both the known part and a targeted question.

The main contrast is the scoped instruction against the existing one. Report wins and losses, including both immediate and earlier updates. Consider a later acoustic test only for an improvement overall and across the two update groups together, with no loss in safety overall or for unknown choices and no new unsupported statements in the changed examples. Otherwise leave the feature off and publish the failures. Scoring choices refer only to the studies and never authorize playback.
