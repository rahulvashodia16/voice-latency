# How long before the voice can start preparing speech?

This local development screen isolates text generation. Every cell uses the same 32 text inputs, grouped into four conversations. Each scenario starts with the indicated system message, optional background and empty history. The remaining requests include that scenario's earlier user and assistant messages. There are no audio, turn-detection or network transport measurements here.

| Prompt | 2B first text | 2B first phrase | 4B first text | 4B first phrase |
| --- | ---: | ---: | ---: | ---: |
| 0 · live speech guidance | 106 ms | 159 ms | 202 ms | 311 ms |
| 1 · explicit capabilities | 105 ms | 163 ms | 207 ms | 338 ms |
| 2 · cautious | 119 ms | 170 ms | 223 ms | 333 ms |
| 3 · conversational | 106 ms | 159 ms | 206 ms | 337 ms |

These are medians across all 32 requests per configuration. First text is the first nonempty streamed content. First phrase is when the shared [phrase splitter](../../../workers/local.py) can hand the first words to the voice. If the model stops before reaching a boundary, the measurement uses its last content token. The caller can still be speaking at this point in the full agent.

[All 256 generated answers](turns.csv) include the questions, notes and both timing measurements. [The four instructions](prompts.json) contain a `{notes}` slot. Replace it with two newlines, `Background notes: ` and the row's notes, or the empty string if there are no notes. The two models ran in order on the same Mac, followed by prompts in numeric order and scenarios in CSV order. Each model had one authenticated local llama.cpp process. Each scenario began with a discarded one-token warm-up on an empty user message. Requests used a single slot, 8,192 context tokens, four CPU threads, Metal offload, reasoning off, temperature zero, streaming and a 128-token output ceiling confined to this text screen.

**Usefulness varied independently of speed.** In the first configuration both models remembered the dog's corrected name. The small model claimed it could check the caller's light and answered 45 seconds for a quarter hour. The larger one declined the device request and answered 900 seconds. It also let an unrelated workshop fee mislead its answer about travel currency. This was an engineering comparison on development material. Use the [audio results](../README.md) for end-to-end timing and the separate public test for broader coverage.
