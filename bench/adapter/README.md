# Can a small fine-tune make this voice agent better?

This is the first experiment. The [follow-up on complete conversations](transfer.md) describes the second adapter, how we aligned training with speech generation, and the rule for choosing what runs in the demo.

**Model attribution.** The learned files `selected.gguf` and `conversations.gguf` are new low-rank updates trained here for Qwen3.5 2B. They contain the modified feed-forward parameters in adapter form. The full base model is downloaded separately. The [MLX weight release](https://huggingface.co/mlx-community/Qwen3.5-2B-4bit/tree/674aaa7240b91e8012fcad5d791b7dfe5ba90207) lists [Qwen3.5 2B Base](https://huggingface.co/Qwen/Qwen3.5-2B-Base) in its upstream metadata and [Apache 2.0](Apache-2.0.txt) as its license. The release’s `model.safetensors` SHA-256 is `713fe7e5d3c3965f7106b0d0ee17615f7869c23c8d327996df8c1196fbcf07d5`. The MLX and serving files are separate conversions, so the spoken comparison is the deployment test.

This is a separate local experiment. Training sees only the 64 original examples in [examples.psv](examples.psv). Eight other examples provide validation loss. None of the training steps read the audio test sets, benchmark scripts, prompts from real callers or recordings. The supervisor uses the same generic system instructions as the local demo. The adapter adjusts the feed-forward layers of Qwen3.5 2B. The recognition, timing, interruption and voice settings stay fixed.

## Comparison specified before training

1. Train twice through the 64 examples in batches of two with the [fixed settings](lora.yaml). Use the saved checkpoint with lowest validation loss at steps 16, 32, 48 or 64. Record all four losses. No questions from the evaluation are used to pick a checkpoint.
2. Compare the unmodified model, extra guidance about spoken delivery, and the selected adapter with the original instructions. Use the same ten audio clips in order in one continuous browser call per variant on each framework. Each call receives identical notes about a fictional repair cafe. Start with clean history. Use medium eagerness, temperature zero and a fresh server for every call. The caller is the macOS Daniel voice at 168 words per minute.
3. Review place, total entry price, missing parking information, payment limitations, item count, correction, an intelligible explanation, missing device access, missing live forecast and final recall. An invented detail or claim to perform an action fails that turn. A request for necessary missing information or an honest limitation can pass. Record recognition and reply failures separately. Compare full call lengths and answer lengths, early starts, misses, median and 95th percentile of caller-side speech gaps. Count a useful turn below 500 ms only if both content and timing pass.
4. Prefer the simplest effective setup. Test results on the same ten questions are development evidence. The original 31 public clips per worker stay separate as a record of the original model. No speed claim based on training loss or length alone.

## Reproduce the training on a Mac

Use a separate environment for training. Replace the model path with a local copy of [the MLX 4-bit weights](https://huggingface.co/mlx-community/Qwen3.5-2B-4bit/tree/674aaa7240b91e8012fcad5d791b7dfe5ba90207). The serving model remains the pinned llama.cpp GGUF. There is a quantization difference between training and serving. Compare the actual replies after conversion.

```sh
uv venv --python 3.12 .local/train
uv pip install --python .local/train/bin/python mlx-lm==0.32.2 mlx==0.33.0 gguf==0.19.0 safetensors==0.8.0
.venv/bin/python -m bench.adapter.data runs/tune-data
HF_HUB_OFFLINE=1 .local/train/bin/python -m mlx_lm.lora --model .local/models/mlx \
  --config bench/adapter/lora.yaml --data runs/tune-data --adapter-path runs/adapter
```

Run the validation pass on the saved snapshots. This matters because the training loop prints validation loss before applying the update at that step. The selection script rechecks the exact saved weights and exports only the low-rank matrices. Base weights stay untouched.

```sh
HF_HUB_OFFLINE=1 .local/train/bin/python -m bench.adapter.select_adapter .local/models/mlx runs/tune-data runs/adapter
.venv/bin/python -m bench.device bench/callers/transfer/input.json runs/device/transfer-base --worker pipecat livekit
.venv/bin/python -m bench.device bench/callers/transfer/input.json runs/device/transfer-prompt --concise --worker livekit pipecat
.venv/bin/python -m bench.device bench/callers/transfer/input.json runs/device/transfer-adapter --adapter runs/adapter/selected.gguf --worker pipecat livekit
```

| Weights | Mean validation loss |
| --- | ---: |
| Original MLX model | 2.2595 |
| Update 16 | **0.8469** |
| Update 32 | 0.8636 |
| Update 48 | 0.8740 |
| Update 64 | 0.8692 |

The selected adapter has 2,359,296 trainable parameters. Lower loss means better prediction of the words in these eight examples. The [validation file](validation.json) records all four losses. To replay the exact checkpoint without training, use `--adapter bench/adapter/selected.gguf`. Its SHA-256 is `b5a1f7b380a412d468323d86a1f238f0379632af1104dcd5f6d1d0f8e4934e17`. Only the experiment loads these weights.

## Which change helped the caller?

Every variant started 17 of its 20 replies in the target window. All six medium-eagerness calls interrupted the same two-part question. The extra spoken instructions produced the most useful replies in time, **16/20**, compared with 13/20 for fine-tuning and 11/20 for the original model. These are six calls on ten shared questions. The results describe these calls and cannot establish a small speed difference between variants.

| Model and framework | Seconds | Mean words | Median gap | p95 | Started in time | Useful in time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Original · LiveKit](../../results/on-device/transfer-base/livekit.flac) | 111 | 22.3 | 423 ms | 511 ms | 8/10 | 5/10 |
| [Original · Pipecat](../../results/on-device/transfer-base/pipecat.flac) | 98 | 18.4 | 409 ms | 466 ms | 9/10 | 6/10 |
| [Prompt · LiveKit](../../results/on-device/transfer-prompt/livekit.flac) | 80 | 12.2 | 419 ms | 454 ms | 8/10 | 7/10 |
| [Prompt · Pipecat](../../results/on-device/transfer-prompt/pipecat.flac) | 95 | 18.2 | 450 ms | 475 ms | 9/10 | 9/10 |
| [Fine-tuned · LiveKit](../../results/on-device/transfer-adapter/livekit.flac) | 65 | 7.1 | 440 ms | 509 ms | 8/10 | 5/10 |
| [Fine-tuned · Pipecat](../../results/on-device/transfer-adapter/pipecat.flac) | 63 | 6.7 | 417 ms | 451 ms | 9/10 | 8/10 |

The adapter's short answers cut total call duration. On turn two it replied with the fee per person when the caller asked for a group total. On LiveKit it lost the correction from lamp to kettle and later recalled the lamp. The base model invented parking and payment details. The prompt reduced those failures and kept the ability to explain something in full.

The table uses complete answer text for word counts. Averages exclude interrupted fragments. Gaps include timed overlaps as signed values. Neither early starts nor doubtful timing can pass. One prompt-only LiveKit response had uncertain timing. See the [per-turn review](../../results/on-device/turns.csv) for the reasoning behind each judgment.

## Separate test of when to speak

The same prompt with adaptive pauses waited through the caller's mid-turn pause on both systems. The medians fell to 370 and 369 ms. Both agents then answered a spoken instruction about magnets in about 700 ms because it sounded like a statement. Draft requests rose from 37 to 85 across the two calls. Only 12 of 20 turns passed both the timing and content checks. Speech recognition changed “meet” to “need” on both calls. One model offered to look up the weather without a tool. Timing and content need separate tests.
