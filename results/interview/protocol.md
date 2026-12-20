# Visitor desk trial

The task is answering questions about a fictional visitor attraction from a paragraph of facts that a presenter can replace. The speaker plays a new scripted conversation through the live microphone interface. Each worker hears the same speech, in its original order, in a single uninterrupted browser call. Use two distinct conversations and two synthetic voices. Reverse the worker order on the second call. No external services or phone routing.

Before any measured call, save the caller clips, question wording, acceptance criteria, implementation hashes, weights selection and operating point. The worker may receive the facts in the notes field, the current audio stream and its own conversation history. It may not receive test prompts, expected answers, clip names, future audio, turn boundaries, or precomputed reply audio. Both frameworks use the existing Qwen 3.5 2B conversation adapter, a high fixed pause setting and blank initial chat history.

## What counts

Measure the gap from the caller's last spoken sound to the first new voiced answer on the 48 kHz stereo browser recording. Exclude call setup, model loading and room join. The call stays connected between turns. Mark source speech at the end of its last detected voiced region and align its trailing half second independently against the captured channel. Use the existing speech detector and alignment checks. Report missing responses, interrupted questions, uncertain timing, unhelpful replies and filler as misses. A useful answer must convey the expected fact or properly decline an unavailable action. A correct answer after a wrong or early opening cannot rescue a turn.

The demonstration passes if at least 9 of 10 replies in **each** conversation on **each** worker meet both tests, with no premature replies. The valid interval is [0, 500) ms. Also report the count with 30 ms of margin at both boundaries. These are descriptive checks for this demo. They cannot establish a population reliability guarantee. Retain every attempt and keep any subsequent development or retest separate. The interruption exercise is a separate, repeated-input control.
