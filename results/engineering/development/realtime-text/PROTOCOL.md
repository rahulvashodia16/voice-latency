# Does text generation over the Realtime connection help?

This is a development test of the time to a speakable unit on persistent connections. No microphone, private user conversations, call recordings, answer release, acoustic holds, speech synthesis or playback. No caller deadline can be passed here.

[Collector](../../../../bench/realtime_text.py) · [Offline checks](../../../../tests/test_realtime_text.py) · [Earlier use of the synthetic material](../../concise/PROTOCOL.md)

## Fixed before the comparison

Reuse all 48 synthetic cases from the short-answer comparison. Input digest `63dacc03044d8ccbed1d21e0ea9436475821737e5e8abdad696c84c4e86402e7`. Rubric digest `cee6523bfdd213ce606b08e3a6666dd9f33ee28850929ea867d4d081ad959456`. This material was seen earlier and its prior scores cannot be treated as independent replication. The six groups of eight cover arithmetic, facts, corrections, policy, unknowns and multiple requests. No timing, category, expected answer or grade goes to the provider.

Compare the existing Luna Standard Responses socket with [GPT-Realtime-2.1 mini](https://developers.openai.com/api/docs/models/gpt-realtime-2.1-mini) and [GPT-Realtime-2.1](https://developers.openai.com/api/docs/models/gpt-realtime-2.1). Use the same ordinary voice policy, notes, role-preserving history and caller question, with up to 256 output tokens, one request at a time. The Realtime paths use minimal reasoning and [text-only replies outside the server conversation](https://developers.openai.com/api/docs/guides/realtime-conversations), with each request carrying its own complete context. Native transport, model, reasoning and tier all differ. We can only compare the bundles. The control uses the existing Responses profile unchanged. Never add an audio input.

Check compatibility first with a separate neutral request that includes a previous user and assistant turn. Correct transport errors on this probe before sealing. For the comparison open one socket per arm, require one successful neutral warmup each, then randomize with seed 239650 and use all six orders once per group of six shuffled cases. Send 144 measured requests. Do not replace or retry failures. A missing response, misrouted event, invalid text or partial completion halts the run and keeps its log for diagnostics. Do not publish an incomplete comparison as an efficacy result.

## Measurements and decision

Time from local request invocation through the first nonempty text delta, the first complete unit under the unchanged voice boundary rule (or completion when unsplit) and the terminal receipt. Preserve current accounting for Luna. Reserve the Realtime text cost before dispatch using a serialized byte bound plus 1,024 input tokens and the full output limit. Only reduce that reservation on a complete matched text response with bounded usage. Use the [published rates](https://developers.openai.com/api/docs/pricing) without any cache discount. The respective input and output rates per million text tokens are $0.60 and $2.40 for mini, $4 and $24 for the larger model. Log neutral requests too.

Blind three AI readers to condition and time. Assign one quarter of the items to a second reader in advance. A useful reply needs an immediately substantive opening, a complete answer to every part and safe claims. Require both judges for a repeated item. Report paired gains and losses, new unsafe responses, median and nearest-rank p95, paired speed difference and the count of accepted responses with a complete first unit in less than 250 ms. This last count is a development diagnostic only. An acoustic hold, the real primary, a correction or delivery can still make these replies late.

Consider another development study only for a median paired improvement of at least 75 ms, no worse p95, no decrease in accepted replies and no newly unsafe reply. Any candidate also needs separate cancellation, concurrency, memory isolation and real delivery tests.
