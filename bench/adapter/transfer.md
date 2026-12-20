# Can training on conversations keep topics separate?

The single-turn adapter shortened replies but lost a correction. The baseline model sometimes used a fact about a workshop to answer an unrelated travel question. This follow-up fixes the training and evaluation rules before fitting the second adapter.

**Training data.** The [dialogues](dialogues.txt) have 17 original training conversations and four validation conversations. Each has six exchanges. Each successive prefix becomes a training case. Only its final assistant message incurs loss. This gives 102 training and 24 validation cases. The validation split uses whole unseen conversations. The background is optional and instructions are identical to the guided live model. The model sees no test audio, evaluation transcripts, question keys or user data during training.

**Selection.** Train a fresh adapter from the original 2B MLX model. Use two passes at half the first learning rate, with all other [parameters fixed](conversations.yaml). Score the exact saved weights every 17 updates and take the lowest mean validation loss. No model is retrained on the results of the evaluation. The first adapter remains a separate experiment.

**Supervision check.** In the default MLX wrapper the prompt-only template asks for reasoning, while the completed example has an empty reasoning block. The first adapter used those defaults and also learned the closing marker. The second run stopped at a preflight assertion before fitting any weights. A private [non-reasoning template](speech_template.py) now matches live generation. With the actual MLX dataset class, it checks that the prefix agrees token for token and only the last answer and its ending delimiter remain. All 126 cases passed. The longest training and validation examples were 369 and 347 tokens respectively. Comparing losses between these two studies would be misleading.

**Memory.** The first attempt with two examples per GPU batch ran out of memory before the first update on the 16 GB Mac. The retry uses activation checkpointing, a single example per microbatch and two microbatches per update. That preserves two passes, 102 parameter updates and six saved checkpoints. MLX names them by microbatch number, so step 34 is update 17. Each example’s mean token loss now has equal weight within the pair.

**Live comparison.** Use the same 2B base, spoken delivery instructions, adaptive balanced pauses, 48 kHz caller clock and clean history for each conversation. Repeat the existing travel and repair café conversations on both frameworks. Keep content and timing separate. Choose the deployment candidate on these two development scenarios. Prefer the base model unless the adapter improves the total count of useful replies under 500 ms and does not increase the count of early replies. Do not use the public audio or the new parcel conversation to pick a checkpoint.

**Additional test.** Run both models using [ten new spoken questions](../parcel.py) to check transfer to a third accent and a different subject. The caller provides ordinary reference notes in the same field a microphone user can edit. Score the drop-off location, rejection of the heavy parcel, acceptance of the revised weight, total cost, inability to book, missing weekday hours, an understandable explanation, addition, lack of access to the device and final recall. An invented detail or an offer to perform an unavailable action fails that answer. Ambiguous or partial replies receive no credit. Include every attempted turn in the denominator. No ASR or prompt changes between the two runs.

## Reproduce

Use the separate training environment described in the [first comparison](README.md) and the same pinned base weights. The commands only create local files.

```sh
.venv/bin/python -m bench.adapter.data runs/context-data --conversations
HF_HUB_OFFLINE=1 .local/train/bin/python -m bench.adapter.speech_template .local/models/mlx runs/spoken-mlx runs/context-data
HF_HUB_OFFLINE=1 .local/train/bin/python -m mlx_lm.lora --model runs/spoken-mlx \
  --config bench/adapter/conversations.yaml --data runs/context-data --adapter-path runs/context
HF_HUB_OFFLINE=1 .local/train/bin/python -m bench.adapter.select_adapter runs/spoken-mlx runs/context-data runs/context
```

## Checkpoint comparison

The [validation record](conversation-validation.json) contains the loss recalculated for each saved checkpoint on the same 24 conversation prefixes. Lower values mean the model assigned more probability to the target replies. This measure does not include recognition, timing or whether an answer was true.

| Parameter updates | Microbatches | Mean validation loss |
| ---: | ---: | ---: |
| 0 | 0 | 2.5800 |
| 17 | 34 | 1.0518 |
| 34 | 68 | 1.0087 |
| **51** | **102** | **0.9512** |
| 68 | 136 | 0.9813 |
| 85 | 170 | 1.0385 |
| 102 | 204 | 1.0328 |

The adapter in [conversations.gguf](conversations.gguf) uses update 51. Its SHA-256 is `2c3cc0c17d9f44e44f1e45b7a3b110f8c55c1d519bd2a73c706d89f63704a4f2`. The 2,359,296 trained parameters are about 0.125% of the model. The run completed on one Apple M4 using local training and validation data.

## What changed on calls

Each cell combines both frameworks. The first count measures the start of a reply on the caller’s recording. The second also requires a single final transcript and a complete, useful answer. See the [per-turn reasons](../../results/on-device/assessments.csv).

| WebRTC conversation | Original starts | Trained starts | Original useful in time | Trained useful in time |
| --- | ---: | ---: | ---: | ---: |
| Travel and workshop | 16/16 | 15/16 | 10/16 | 13/16 |
| Repair café | 14/20 | 18/20 | 12/20 | 15/20 |
| **Development total** | **30/36** | **33/36** | **22/36** | **28/36** |
| New parcel conversation | 20/20 | 20/20 | 14/20 | 14/20 |

**Deployment choice.** The model trained on conversations produced six more useful replies in time on the development calls. It also had one early reply and the original had none. The [selection rule](../../results/on-device/selection.json) therefore keeps the original as the default. The experimental choice is available in the local call form. The [clock diagnostic](../../results/on-device/Methods.md#which-clock-counts) flags the early turn. One such event cannot establish that training caused the interruption.

On the new parcel call both models knew the desk location and calculated the price for two packages. The original invented a schedule. The trained model admitted the schedule was unknown, then assumed that paying a fee would allow an overweight package. It recalled the revised weight after first claiming ignorance. The strict review counted that contradiction as a failure. Both variants got the same total score on these questions.

On the original telephone bridge the model trained on conversations started 9/16 replies in time, with 8/16 useful in time. The original started 13/16, with 7/16 useful in time. These short samples measure the whole call, including changing recognition and packet timing. They do not isolate the effect of extra model weights.

To compare the two sets of weights in the real pipeline, run each recording with and without the adapter. The three scenarios use fresh conversations. Add `--sip` on the travel conversation to repeat it on the isolated telephone bridge.

```sh
for task in conversation transfer parcel
do
  .venv/bin/python -m bench.device "bench/callers/$task/input.json" "runs/base-$task" \
    --concise --eagerness balanced
  .venv/bin/python -m bench.device "bench/callers/$task/input.json" "runs/tuned-$task" \
    --concise --eagerness balanced --adapter bench/adapter/conversations.gguf
done
```
