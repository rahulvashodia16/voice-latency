# Can two partial hearings start the right answer earlier?

## Before the first recording

A separate writer supplied two new conversations, ten questions each. The writer did not inspect the agent, policies, credentials, or project data. The [renderer](../../../bench/prospective.py) uses macOS Karen on the first and Rishi on the second at 158 words per minute. A two-part turn in each has 500 ms between the recording segments. The voice agent receives microphone samples and one ordinary paragraph of notes per call. It starts each conversation with empty history. Grading criteria are separate.

* Source scripts SHA-256 `c5e0c1a46616ce62eae88908e76b881fb7c976b81ba09af128cc6da3e7ee2dc4`.
* Criteria SHA-256 `23a6605fccaf6f31da191bba9cb539373d159545df858d08573817abbfd8cd62`.

Run both conversations on two workers and compare two private drafting policies in matched blocks with seed 64102. Use the same regional primary, v2 local preview with a blank-only retry, Luna Standard, Flash, isolated browser input, PCM, high eagerness and unchanged eligibility to speak. Both policies use the same fixes for local port collisions and SDK text handling.

* **Combined** may propose text early, prepare an opening privately and request a primary end under the existing guard.
* **Joined** also considers recent local progress over a primary prefix and can append one or two locally heard words after a unique shared phrase. It skips some superseded prefixes and competing local revisions. An inferred combination can only start private writing. Primary confirmation still requires the complete exact request. A superseded draft cannot give itself permission to speak.

## Assessment

The development comparison has eight conversations and 80 offered turns. Keep the complete schedule even on failure. Check the recorded caller and return on the same sample clock, count early starts as misses and retain the ±20 ms sensitivity check. Judge the audible opening, all requested parts, corrections and unsupported claims separately, with labels and clocks hidden. An AI listener hears every recording, using the original question, notes, criterion and independent return transcript. Count every offer in rates.

Report speed and correctness together by strategy and worker, including displaced useful answers, joins actually used, reservations and cancellations. These are repeated synthetic dialogues on one machine. They cannot establish an advantage on human calls, support a change to the default or alter the [frozen independent studies](../PROTOCOL.md).
