# Checking the last word did not improve caller outcomes

Leave the [extra check](../../../workers/end_guard.py) off. In this repeated development comparison, each policy had nine audible starts within the half second. One fast reply with the check repeated an obsolete day. The control delivered **9/40 useful replies in time** and the candidate delivered **8/40**.

[Plan](PROTOCOL.md) · [Listen to the Rishi calls](guarded-1-1/Listen.html) · [Listen to the Daniel calls](guarded-2-1/Listen.html)

Both continuous ten-question scripts used the same notes, two voice frameworks, regional Flux, local v2 blank retry, Luna Standard and Flash. All 80 offers remain in the score. Independent AI listeners each listened to one shuffled set of 40 browser returns, with the reference material and a separate return transcript. Review hid caller delay, worker, policy and requested answer text.

| Variant | Useful | Useful under 500 ms | Returned starts | Median / p95 | Drafts | Submitted / released speech units |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Combined | 37/40 | 9 | 39 | 803 / 1,276 ms | 216 | 2,602 / 2,270 |
| Guarded | 33/40 | 8 | 35 | 814 / 1,462 ms | 215 | 2,575 / 2,014 |

* The candidate gained one useful answer and lost five. It gained three timely answers and lost four. LiveKit went from 17 to 16 useful and four to five timely out of 20. Pipecat went from 20 to 17 useful and five to three timely out of 20. There were no measured early starts. Eight successes in each condition survived a louder onset threshold. Shifting the end of the question by ±20 ms retained eight and seven respectively.
* On [Rishi](guarded-1-1/turns.json), the candidate gained one useful answer and two timely ones. The control got a limitation right but made a false claim about what was in the notes. On [Daniel](guarded-2-1/turns.json), the candidate lost five useful and three net timely answers. [First matched set](guarded-1-1/paired.csv) · [Second matched set](guarded-2-1/paired.csv)
* Seven deferrals affected five offers. Both policies had 58 primary end events with 18 split questions. The control requested 42 manual ends and the candidate 41. No speech retries or playback cancellations were logged. [Rishi events](guarded-1-1/activity.csv) · [Daniel events](guarded-2-1/activity.csv)
* All six silences occurred on Daniel. One was in the control. In each, the last endpoint was a native model decision. The microphone still had sound 120–230 ms past the covered audio, so the worker withheld the answer. None of the six had a logged deferral for that offer. The difference cannot be attributed directly to the new check. Three missed a change to Thursday. All three following replies confidently repeated Tuesday. The other silences were on a request about museum hours and two time conversions. These motivate checking [the native decision](../end-confidence/PROTOCOL.md) and [the effect on later memory](../missed-context/PROTOCOL.md).

The [first](guarded-1-1/summary.json) and [second](guarded-2-1/summary.json) study windows together estimated $0.642800 for combined and $0.637406 for guarded. Separate return transcription reserved $0.32. [How costs are counted](../COSTS.md).
