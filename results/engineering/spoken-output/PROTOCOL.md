# Can the choice of voice change the actual caller delay?

A [fixed-clock calculation](../development/voice-wait/README.md) found that a small transport improvement alone would rarely close the gap in recent recordings. The local synthesis observations deserve a matched test. Compare a **separately selected local voice** with the three-API setup. Keep the three-provider default. No fallback may silently switch between them.

* **Combined** uses the assisted recognizer and ElevenLabs Flash v2.5.
* **Phonon** runs the same recognition and answering path with the existing local Phonon 31M English voice. This arm sends no speech requests to ElevenLabs. A listener may recognize a voice. Hide configuration, framework, timing and generated text.

Use regional English Flux, v2 blank-only retry for the private preview, Luna Standard, high eagerness, the normal acoustic and conditional holds, one private voice slot, both LiveKit and Pipecat and muted Chromium with isolated PCM. Do not use a glossary, dispute routing, joined readings, extra end checks, repeat questions or the HTTP backup. Both calls begin with empty history. No answers or end marks go to the agent. Hold the environment, software and answer profile fixed across both dialogues.

A separate writer who could not see the implementation supplied two unfamiliar ten-turn English conversations, including an explicit correction, recall, a pause, an unserviceable request, calculations and a question with multiple parts. Use the [existing renderer](../../../bench/prospective.py) at its normal rate, Karen then Rishi. Preserve both sets and all 80 offers, including any failures. Freeze each schedule before receipt. Seed 64102 with arms listed as combined then phonon for the first dialogue and reversed for the second.

Require actual return speech with the [same acoustic boundaries](../PROTOCOL.md). The primary comparison is useful starts in the range from zero to strictly under 500 ms. Count matched gains and losses for usefulness and timeliness. Inspect adverse starts, delivery and pronunciation, spelling and quantities, applications of corrections, missing answers, continuity and cancellations. Keep the per-provider costs and extra validation cost separate. Have an independent blinded AI listener hear all 40 clips per dialogue with a return-track transcription. Require complete, safe and useful audible answers. A voice advantage in this development screen needs verification on independent speech.

Input script SHA-256 `584c60757789c033a9c3f7739cef352f4a11cade391191e62e1c19fd6613ba6d`. Criteria SHA-256 `f9a9dd534fd89e10ab817df884bbdf1fb5c4c47ea6b124b2999a77a57396ea1e`. The design was set before inspecting either script.
