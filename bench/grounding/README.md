# Can the agent correct a caller who is mistaken?

The first [AI visitor](../../results/on-device/guests/livekit.json) suggested a time that disagreed with the facts supplied to the agent. Both implementations then gave the same unsupported answer and miscalculated the cost. The raw recordings stay available.

## Comparison plan

Use [eight other conversations](cases.txt) to compare the original model and the conversation adapter with two sets of instructions. Each model has to live with its own previous replies. Only the scenario description and the current and previous messages reach the model. The evaluation keeps the criteria on the caller side. Six settings concern a fictional service. Two have no external reference. Include the original 4B model as a speed and quality comparison. Run one model at a time with the same local server settings, an empty initial conversation and a discarded first token on an empty user message to load the shared instructions.

Also train one fresh 2B adapter focused on following a reference while remembering corrections. Include separate original examples about ordinary tasks, advice, private information, unavailable services and factual questions. Keep the entire training corpus separate from these conversations, the earlier audio tests and the visitor. Use the same optimizer, template check, context length and checkpoint rule as the [conversation adapter](../adapter/transfer.md). Evaluate all six saved checkpoints on validation data only. None of the test cases or visitor recordings can select a checkpoint.

The [study](study.py) records the time to the first text and to a phrase that the synthesizer can start reading. A 160-token ceiling applies only to this text screen. For each of the 40 answers score whether it meets the written criterion without adding unsupported assertions. A truncated answer fails. Unknown or ambiguous answers get no credit. Score the actual answers before summarizing the comparison.

For a follow-up audio test, choose the highest number correct among 2B variants with median first phrase below 200 ms on this screen. Resolve ties by preferring original weights, then original instructions, then the earlier adapter. Keep the original as the baseline and retain all recordings. Use the same caller goal and notes over SIP. Its questions following the first exchange may differ because the caller can hear the agent. Replaying this scenario can show whether the failure still happens. It is not an independent quality estimate.

The released on-device baseline and first fine-tune keep their existing labels and measurements. An additional option for supplied facts has to earn at least three more correct answers than the original live model on this screen and improve the visitor calls. It cannot replace a previously selected baseline retrospectively. Every half-second result must come from recorded audio.

## December 19 replication

The [new results](../../results/on-device/grounding/summary.json) compare all eight settings on the same M5 Mac, with one model loaded at a time. Earlier 4B, 2B and conversation-adapter records remain in `runs/device/ground`. This replication uses its own [blinded assessments](../../results/on-device/grounding/review.json).

The [new adapter](reference.gguf) contains low-rank feed-forward updates to the [MLX Qwen3.5 2B release](https://huggingface.co/mlx-community/Qwen3.5-2B-4bit/tree/674aaa7240b91e8012fcad5d791b7dfe5ba90207) under [Apache 2.0](../adapter/Apache-2.0.txt). The serving weights are a separate pinned conversion. Training used MLX on this Mac, [the saved settings](lora.yaml), 276 training and 52 validation examples. The spoken prompt check verified all 328 token prefixes. At 415 and 393 tokens the longest examples fit the 512-token window. The run used 552 microbatches, two per update. [Validation losses](validation.json) selected microbatch 276, update 138. The exported adapter SHA-256 is `abfc305fb37d2f4d481a0515f2c094c815b30c1336cfeb452fe24f58f25a348e`.

Three AI reviewers received 64 shuffled five-turn conversations in [blinded packets](blind.py), each with a visible criterion and no model label, timing or prompt. They reviewed all 320 answers. There were 259 distinct question-answer pairs. Exact repeats received consistent pass or fail decisions. This is a development comparison. The one-answer margin over the earlier adapter is too small to establish general superiority.

| Model | Instructions | Correct / 40 | Median to first phrase, ms |
| --- | --- | ---: | ---: |
| 2B | Original | 17 | 157.00 |
| 2B | Reference | 25 | 153.70 |
| 2B plus conversation training | Original | 28 | 155.95 |
| 2B plus conversation training | Reference | 22 | 147.25 |
| 2B plus reference training | Original | 29 | 172.50 |
| 2B plus reference training | Reference | 29 | 168.25 |
| 4B | Original | 33 | 377.55 |
| 4B | Reference | 32 | 405.50 |

The tie rule picked the new adapter with original speech instructions. It still made arithmetic errors, missed a correction and omitted required information. Only a separately recorded call can demonstrate spoken performance.

