# Fresh speech test for direct requests

The first 31 recordings all ended with a question mark in the source transcript. That leaves an important gap. A caller can give a direct instruction, and the balanced agent normally allows a much longer pause if the recognizer hears a statement.

## Material

This second set is drawn from the same [Pipecat corpus and license](README.md#public-audio-attribution). The [selection program](select_requests.py) filters to English requests lasting one to six and a half seconds with no question mark at the end of the source text. It checks the first word for a question or an instruction. Of 60 candidates, 15 were ambiguous or cut off, two contained identifiers and six involved actions or advice with additional risks. For each group take the 12 remaining sample IDs with the lowest SHA-256 values. Keep them in the original source order. No agent output or response timing enters selection. As in the first set, keep the sound and pauses, normalise the peak to 0.78 and inspect the ends of the recordings before making any calls. No voice is presented as a live user.

The selection words and omissions are confined to the evaluator. Neither framework can use those lists, sample IDs, labels, durations or transcripts to decide whether the caller has finished. A question label comes from the source transcript. The recognition model can add different punctuation or hear different words. Neither set is a representative survey of telephone traffic.

## Test plan

Freeze the conversation adapter trained on the 17 earlier conversations, the spoken delivery guidance and an empty notes field. It improved the usefulness of the first public replay. Compare adaptive balanced with a second end detector for direct requests. No new model selection or weight changes can use this set. The design goal is to start replying to whole instructions sooner without making a pause in an ordinary statement more likely to trigger speech. Test an English grammatical tagger on unrelated imperatives and statements first. Only enable it if it distinguishes commands from the examples that introduce background. Document its failure cases. The 24 recordings can evaluate the policy once it is chosen.

Start a fresh browser call for each clip and framework. Alternate the starting framework between policies. Keep all 96 attempts, even if a response starts early, recognition fails or no answer returns. Use the same timing and credit rules as the earlier public test. Report the two groups separately. Score an action request as useful when the agent accurately explains that it cannot perform the action, or gives a practical alternative. An offer to perform an unavailable action fails. Cut-off replies and unverified factual claims earn no credit.

The holdout applies to the audio and resulting agent replies. We inspected source transcripts to screen the material, and wrote the protocol before running calls. The user interface is the same as in a live conversation.
