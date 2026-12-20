# Can a second recognizer catch a bad reading?

**Keep the check offline.** On 216 short spoken clips the small recognizer flagged 14 of 17 clips with an audible defect and would have rejected 26 listener-approved readings. The larger one would have rejected 18 good readings and missed five defects. Both passed the clipped ending. An exact transcript cannot certify that the voice sounded right.

[Every check and timing](report.json) · [Reproduction instructions, source, frozen plan, readings and tests](method.zip) · [Flash recordings and original listening results](../flash-pauses/README.md) · [Phonon comparison](../phonon-sampling/README.md)

| Decoder and speaker | Flagged among listener failures | Would reject among listener passes | Median screen | p95 screen |
| --- | ---: | ---: | ---: | ---: |
| Small · Flash | 4/5 | 22/139 | 38.7 ms | 49.5 ms |
| Small · Phonon | 10/12 | 4/60 | 36.3 ms | 49.7 ms |
| v2 · Flash | 3/5 | 15/139 | 102.7 ms | 142.9 ms |
| v2 · Phonon | 9/12 | 3/60 | 94.9 ms | 124.8 ms |

The checks flagged seven of eight insertion cases each. Across both voices, an agreement requirement would have flagged 11 of 17 listener failures and 15 of 199 accepted takes. Taking either flag would have caught 15 failures while rejecting 29 approved takes. These are repeated readings of the same material, and these combinations were calculated after the individual screen. A discrepancy may be unrelated to the problem the listener heard. Substitutions and unclear speech do not isolate pronunciation errors.

We verified 222 recording digests and used six recordings only for warming the two private decoders. Each received PCM in isolation, with no text, model prompts or labels. The parent compared the reading and the requested text using the existing word and number normalization. It logged a mismatch for any remaining difference. Both model runs finished before the observations were joined to the blinded listening labels. No API calls or new voice generation were required.

Screen time begins with complete decoded source audio in memory and includes resampling, local process communication, transcription and comparison. It excludes receiving the last sample from synthesis. The small decoder started in 593 ms and v2 in 1,190 ms. Model loading can occur before a call, but a rule that checks a whole phrase also has to wait for the end of that phrase. [Prior measurements](../voice-tail/README.md) show what that could cost a caller. No audio was withheld or authorized by this experiment.
