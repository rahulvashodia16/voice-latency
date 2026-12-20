# Can a smaller local writer meet the quality requirement?

Compare three text-only checkpoints through the same authenticated local llama.cpp server, one at a time. The private controller and the [pinned download list](../../../../scripts/compact-models.json) identify the exact weights. Keep model files on this Mac. Consult the licenses before deployment, including the terms governing commercial use in the [Liquid license](https://huggingface.co/LiquidAI/LFM3-1.7B-GGUF/blob/main/LICENSE).

* [Liquid LFM2.5 1.2B Instruct](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF), QAD Q4_0. Use this smallest model as the within-screen comparison.
* [Liquid LFM3 1.7B](https://huggingface.co/LiquidAI/LFM3-1.7B-GGUF), QAD Q4_0. Set `enable_thinking` to false. [The authors](https://huggingface.co/LiquidAI/LFM3-1.7B) warn that this setting alone can be unreliable.
* [Google Gemma 4 E2B](https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf), QAT Q4_0. Text only, with the same flag as LFM3.

Use the earlier [prompt preparation procedure](../prefill/PROTOCOL.md), 48 synthetic requests and same order within each block. Draw block order with seed 161203 after shuffling questions. Use an empty startup message. Prime the shared system message with notes, earlier dialogue and a blank user request for one output token before each new request. Discard that token. Send the current question only in the measured turn. Preserve the existing policy, zero temperature, cache request, 256 token ceiling, output boundary and inclusion of failed cases. Use each model's own chat template with server reasoning off.

A protocol error stops the comparison. No replacement offers. In addition to length limits and empty answers, count nonempty reasoning or tool fields and leaked reasoning or tool control tags as failures. Drain and discard such a reply. Never extract a preferred answer from a longer response. Retain incomplete attempts as failures. The text panel and grades are separate from inference. Use a neutral geometry question only to verify compatibility before preparing a run.

Record startup, priming, first content, first speakable boundary and terminal times. Give both primed and priming-inclusive results. Record actual prompt-cache counters when available. Use three blinded AI readers with the 12 preassigned duplicate questions for every model. Require agreement for a positive decision on each of a useful opening, completeness and safety. The opening and full answer must honor requested units, corrections, conditions and limitations. Filler, invented actions, ungrounded policy claims and incomplete qualifications fail. Retain all attempts.

Use the same acceptance criteria as before. Match the historical Luna comparison on accepted and safe counts, review every additional unsafe reply individually, and improve time to a useful opening. Report accepted openings below 250 ms and below 500 ms. These models still need recognition, synthesis, correct handoff and caller recording before any claim about half a second. The historical reference uses other conditions and reviewers. No independent human material is used here.

[Collector](../../../../bench/compact_writer.py) · [Shared scoring](../../../../bench/prefill_study.py) · [Protocol tests](../../../../tests/test_compact_writer.py)
