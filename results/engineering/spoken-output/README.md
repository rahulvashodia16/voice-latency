# How far can faster speech synthesis move a call?

The on-device voice yielded **11 useful starts under half a second in 40 attempts**. ElevenLabs Flash yielded **5/40**. The local version gained eight timely replies and lost two on matched questions. Both voices still missed most of the deadlines. Keep the three-provider route available and treat the local voice as a separate experiment.

[First dialogue](phonon-1-1/Listen.html) · [Second dialogue](phonon-2-1/Listen.html) · [Plan](PROTOCOL.md) · [Voice implementation](../../../workers/hybrid.py)

## What reached the caller

Both frameworks heard the same two synthetic conversations, using the regional English primary, v2 blank-only preview retry, Luna Standard, isolated PCM browser input and the same release checks. We used one writer for the pair of scripts and a different AI listener per script. Listeners heard all recordings with the clock, generated text and method hidden. The voices were audibly different. All 80 recordings were aligned, every offer counted and there were no detected early starts. Each conversation had ten requests for each worker and each voice. The two voices also change resource use and the details of delivery. The comparison does not isolate a single network hop.

| Caller and voice | Useful | Useful under 500 ms | Median caller gap | p95 | Median wait for first voice block |
| --- | ---: | ---: | ---: | ---: | ---: |
| Karen · Flash | 16/20 | 1/20 | 915 ms | 1,128 ms | 197 ms |
| Karen · Phonon | 16/20 | 4/20 | 1,072 ms | 1,108 ms | 20 ms |
| Rishi · Flash | 18/20 | 4/20 | 691 ms | 1,064 ms | 194 ms |
| Rishi · Phonon | 19/20 | 7/20 | 517 ms | 839 ms | 21 ms |

| Worker and voice | Useful | Useful under 500 ms | Median caller gap |
| --- | ---: | ---: | ---: |
| LiveKit · Flash | 17/20 | 3/20 | 707 ms |
| LiveKit · Phonon | 19/20 | 6/20 | 648 ms |
| Pipecat · Flash | 17/20 | 2/20 | 754 ms |
| Pipecat · Phonon | 16/20 | 5/20 | 580 ms |

For useful answers regardless of speed there were four gains and three losses. The local voice lost one useful answer overall on Pipecat. Moving the caller-end mark both ways by 20 ms leaves five timely successes with Flash and ten with Phonon. The stricter return volume threshold gives the same two counts. The first-block waits run from matched synthesis submission to prepared audio, before delivery. They do not measure when a caller heard the answer. Across both scripts the caller medians were 734 and 600 ms respectively.

## What went wrong

On Karen’s calls, the one-second hold was the final constraint for eight Flash and ten Phonon replies. Wording such as “you need” occurred in explanations of quantities. On Rishi’s calls there were **no** such holds. The latter calls saw a much larger change in the median. Both the generated wording and the conference timing can vary. Shortening every hold could expose delayed conditions or a spoken correction.

In the first conversation the question concerned a kite activity. Four replies incorrectly explained quantities using cards. Three described putting children in bags after “kits” was heard as “kids.” Each had a correct number but an unsupported claim. One additional Flash answer in Pipecat stopped mid-word after “twelve more.” The full sentence appeared in the release event. See [the late delivery analysis](../development/voice-tail/README.md). On the second conversation all three misses involved the start time for notices. Two denied having enough information. One gave only the three-minute offset. The provided schedule implied 6:03.

[Karen decisions](phonon-1-1/turns.json) · [Rishi decisions](phonon-2-1/turns.json) · [Karen matches](phonon-1-1/paired.csv) · [Rishi matches](phonon-2-1/paired.csv) · [Karen stages](phonon-1-1/diagnostics/outcomes.csv) · [Rishi stages](phonon-2-1/diagnostics/outcomes.csv)

## Cost of these calls

The local voice explicitly omits ElevenLabs and has no estimate for hardware or energy. No worker silently fell back to another voice. The [first ledger windows](phonon-1-1/summary.json) and [second ledger windows](phonon-2-1/summary.json) cover eight calls. The extra Deepgram transcription of all eight recordings cost an estimated $0.32, separate from the table.

| Output | Deepgram | OpenAI | ElevenLabs | Estimated total | Per timely answer |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flash | $0.160000 | $0.015605 | $0.568980 | $0.744585 | $0.148917 |
| Phonon | $0.160000 | $0.015364 | $0 | $0.175364 | $0.015942 |

The Flash calls initiated 223 text drafts and submitted 3,161 speech units for 2,741 released. Phonon initiated 220 drafts and submitted 2,976 units for 2,620 released. Release is a worker event and cannot certify audible delivery. The aggregate advantage on two synthetic conversations does not support a general release. [Evidence standards](../ELIGIBILITY.md)
