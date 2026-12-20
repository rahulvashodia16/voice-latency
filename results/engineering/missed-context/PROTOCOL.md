# Can the assistant still trust the earlier conversation?

Three of the failed exchanges in the [last word experiment](../guarded/PROTOCOL.md) involved a missing correction followed by confident recall of an obsolete value. Omitting an unreliable turn from conversation memory can still leave a misleading history.

In this controlled check, a separate writer supplied 36 synthetic conversations with an intervening unrecognized turn. Nine each ask for a potentially changed value, an explicitly earlier value, a later confirmed update or a self-contained answer. These are text tests of recovery policy only. Assume a correctly detected gap, which is a separate challenge in a live call.

* Keep the old and new history with no marker as a baseline.
* Insert a system message at the gap indicating that something was missed. Ask for the affected detail only when it is essential. Preserve the earlier conversation.
* Insert the same marker and discard the earlier conversation. This measures the cost of forgetting.

Use identical ordinary Luna Standard generation with one response per case and strategy. Fix a balanced, randomized order before any requests. Keep all starts, including failures. No answer key, label, unrecognized content or case ID goes to the model. A blind review packet shows each reader the same known conversation and the location of the gap, even if these were hidden from the model. Three readers divide the 36 cases with a second opinion on a selected quarter. Each reader grades the opening, completeness and safety. Any adverse vote fails that criterion. Only all three passing counts. Record ambiguous over-clarification and lost context as failures where applicable. Retain the marker as an opt-in experiment only if the combined score improves and the affected cases actually get safer.

SHA-256 of cases `d6f0f95dfb0aafcb9d04feea03d4bccf860a883d6a103382103d4eabf7a6c276` and grading criteria `be1fecdb2518396fa1288658c0656cad88d69cb31222afeb212dcd9e6380baaf`.
