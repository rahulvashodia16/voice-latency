# Second test on fresh visitor questions

The first pair of conversations revealed a weekday error, speech over a correction, and a transcription error. The original scores stand. Both replays use the original recordings and are development checks only.

For this second evaluation, keep the original scoring rules, model weights, local recognition and synthesis from [the first protocol](protocol.md). Use the existing reference guidance with the adaptive fast pause detector for both workers. The detector waits for 176 ms of quiet after likely questions and 560 ms otherwise. The short setting can still interrupt a caller after a complete question.

Use two new fictional locations, twenty new questions, two synthetic voices and reversed worker order. Save the test inputs and hashes before the calls. Each worker must give useful answers under 500 ms on at least 9 out of 10 turns in each conversation, with zero premature starts. Report all four calls. Do not count replays of earlier prompts as fresh tests.
