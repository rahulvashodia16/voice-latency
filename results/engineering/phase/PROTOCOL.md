# Does frame alignment explain some withheld turns?

In the [earlier comparison](../end-confidence/README.md), all seven ordinary single-end attempts without an optimistic release gate began off an 80 ms boundary of their input stream. The recordings were different at different start positions. This post hoc finding could be a coincidence.

## Matched test

Compare four concurrent streams of the same development conversation. Each uses the same minimum quiet rule and ordinary manual policy. On connection each primary receives a fixed 0, 20, 40 or 60 ms of initial digital silence through its normal setup method. Keep the entire recording, pacing, quiet between questions, wall-clock start, capture alignment and reference endings unchanged. Subtract only the exact amount prepended from the decoder’s reported window during the live microphone check. The primary alone knows how many samples it received. No script, future audio, timing marks, expected words or alignment of an individual utterance reach the agent. The offset applies once to the whole call and never changes in response to a test clip or transcript.

Run both 0.70 and 0.80 end confidence as separate matched blocks. For each of the four [earlier conversations](../end-confidence/PROTOCOL.md), alternate which threshold goes first, with 0.70 first on Rishi and the short ambiguity call. Seed 804319. Record all 456 offers, including connection failure or schedule slips. This is a recognition experiment with no private decoder, generated answer, voice or audio delivery. The primary test compares missing gates and exact ready opportunities before 400 ms across the four positions at 0.70. The second threshold checks robustness. Compare by both fixed connection setting and the resulting position of each question in its own stream. The latter is a diagnostic only, since the worker cannot see wave-file starts in a live conversation.

## Decision

Prefer no change unless a single setting has fewer missing gates and no loss of early exact opportunities, overall word accuracy or control of premature gates and splits. Show the failures as well as the improvements, the range across settings for each clip and any single-stream setting versus the unattainable choice of a different best setting for each clip. Conditions are repeated measurements and the two threshold blocks take place at different times. A better recognition result still requires a new return-audio experiment. The experiment cannot license playing a proposal despite evidence of a correction.
