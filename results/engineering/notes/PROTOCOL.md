# Does a short answer from the notes buy time?

This is an offline experiment on fresh English questions written for the project. Only notes and an individual question reach a model. None of the operations here authorizes speech. The caller can have arbitrary notes, including none. The agent must be able to fall back to ordinary generation.

## Material

An independent agent wrote 72 invented contexts, one question per context, along with separate assessment criteria. The writer had no access to model code or other project material. Each half contains six questions in each of six groups. They cover direct facts, reworded facts, multiple parts, exceptions or false premises, missing or ambiguous information and corrections. Use the first 36 for development. Freeze the selected approach before answering the remaining 36. The material is designed to expose failure modes. It does not estimate how often people would ask these question types.

* Input SHA-256 `e2a99e79104e9e63eb227c4a8e1ad28e4ff33edbcecd9867b87ece51489b814b`.
* Separate criterion file SHA-256 `1349b1e88e7dd2eb5897e3e72feadd4a28c39b8bce4baa7f9b7b284cc5259b13`.
* The writer stratified the split with seed 800191. The evaluation uses seed 543102 to shuffle questions within each split. [Driver](../../../bench/note_study.py)

## Comparison

1. Ask the standard Luna profile for an ordinary spoken answer. The [metered request](../../../bench/reply_policy.py) includes no examples or criteria. Simulate fallback using this same response when a local policy declines. A fallback is not an additional observation of the cloud service.
2. Run [deepset TinyRoBERTa](https://huggingface.co/deepset/tinyroberta-squad2) on one CPU thread in an isolated process. Use the [ONNX Community export](https://huggingface.co/onnx-community/tinyroberta-squad2-ONNX/tree/7c9f69b7e6228375169a4553bcfa6639152e3a69) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Compare 8-bit integer weights with the full-precision export. The model trained for SQuAD 2.0. Avoid existing SQuAD-derived questions for this experiment. Public development scores cannot establish reliability on different material. See [Kamath et al., ACL 2020](https://aclanthology.org/2020.acl-main.503/).
3. In a separate process, ask the original on-device Qwen3.5 2B model to quote one complete answer from the caller's notes or decline. Compare literal matches with the local reader. Never provide a reference span to a model.
4. Run a simple grammar control that inverts a unique affirmative statement containing a form of “be.” Check the result with and without requiring agreement with the extracted span. This control can still choose the wrong kind of fact.
5. Check a restricted selection of short, unique spans. The [rules](../../../bench/note_reader.py) require a direct question and exclude several signs of dependence, correction or qualification. Record separately when the generative quote agrees with this selection. Neither literal agreement nor a model score guarantees that an answer is warranted.

Preselect the 8-bit reader for the main comparison. Report coverage and errors separately for every rule. A missed response, unsupported assumption, partial answer, wrong opening or unnecessary clarification fails. Deduplicate identical text for the same question across conditions before blind review. Shuffle it and include the notes, question and criterion. Have one blinded AI reader assess each distinct output and another assess a preselected quarter of the questions. Require agreement to pass a disputed criterion.

## What would justify a live trial?

Of the local rules, advance only a rule with at least six accepted local answers out of 36, zero incorrect local substitutions and no decline against the paired cloud control. This is an engineering screen. It cannot certify a replacement even if performance on the second half meets the same checks. Prefer more correct local answers, then fewer model calls and lower median processing time. Keep abstentions and omissions visible. If no rule qualifies, keep the experiment offline.

Measure warmed processing time, including the round trip to the local process, and log startup separately. Do not add or subtract isolated medians to forecast caller performance. A sound timing claim requires an actual return recording with every offered call retained. The [independent evaluation](../PROTOCOL.md) is fixed separately and cannot gain any credit from this experiment.
