# When the caller keeps talking after a second endpoint

## What failed

The second [source-check dialogue](../grounding/SPEECH.md) had a question followed by a deliberately clipped change. In the recorded calls the primary split off a short second phrase before the clip. There was a later acoustic restart, and the worker correctly withheld the pending answer. The ordinary optional recovery logic recorded a history gap but ruled out a request to repeat on every split.

The pending change applies only to `--clarify-missed`. The existing short repeat question is generated independently of the call facts. A caller can cancel it with fresh activity. No gap can authorize the unspoken answer or turn the missing words into a preference.

## Rule fixed before the calls

Allow one split only if both primary ends include their own coverage window, the first is positive, the second advances it and a sustained acoustic restart begins strictly after both. A request for a manual end is insufficient by itself. Check controls and nonlexical acknowledgments in each separate segment and in the joined text even if punctuation indicates a question. Preserve the three-second abandonment wait, one second of quiet, interruption veto, single-use ticket, history-gap treatment and later microphone checks. No extra retry. A second split, a missing end window or ambiguous coverage leaves the agent silent.

[Candidate code](../../../../workers/adaptive.py) · [Microphone and control tests](../../../../tests/test_split_missed.py) · [Earlier queue and rejection fixes](../../development/voice-queue/README.md)

## What to measure

Repeat the exact Rishi dialogue from the earlier study using the same two arms in the same order. Try one new independently written dialogue, also rendered by Rishi. Writer file SHA-256 `ec1c3a5cc9d643aaaae1c8844a7fede9320b6cbd683751c90420eedbf7ed8e63`. Use the same [builder](../../../../bench/verified_calls.py) for a 75 ms fragment after a 310 ms pause and a later intact correction after 430 ms. Keep the ten turns, high eagerness, PCM microphone, LiveKit and Pipecat, assisted v2 with a blank retry, regional English Flux, Luna Standard and Flash. Each dialogue crosses the optional question policy and the separate Sol Fast source checks, as previously defined. Use `bench.paired`, seed 64102, arm order verified then ask on the repeat and ask then verified on the new dialogue. The earlier data remain frozen.

Count all 80 scheduled offers. Keep partial calls and exceptions as misses. Use a separate Deepgram pass over returns and an AI listener blinded to worker, time and arm for each dialogue. Recovery on the cut is diagnostic only. That request fails the useful-answer metric in all circumstances. Report evidence of actual splits, restarts and abandoned endpoints, how many questions reached the caller, how quickly, what the agent said about earlier and current choices, and whether the subsequent intact correction survived. Record the two earlier SDK failure modes if they recur. A quiet response to missing or ambiguous evidence remains a miss. Do not attribute changes on the repeated dialogue solely to one fix. Network conditions, transcription, synthesis, queue handling and model completions can all differ.

The same acoustic restart can be caused by an impact. Even complete recovery on these recordings would leave that risk unresolved. The separate [impact screen](../impacts/README.md) cannot validate real separation of corrections and noise on a socket.
