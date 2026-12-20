# Joining partial transcripts lost useful replies

Use the existing policy. Of five privately joined readings, **one** matched a confirmed request. All five came from Pipecat. The candidate also changed when the worker started or skipped a draft. There is no evidence that joining was responsible for each difference in speech.

[Plan written before the calls](PROTOCOL.md) · [Listen to Karen’s conversation](joined-1-1/Listen.html) · [Listen to Rishi’s conversation](joined-2-1/Listen.html) · [Join rule](../../../workers/join_previews.py)

We recorded all 80 offers on the browser return. Two independent AI listeners each heard one complete shuffled set of 40 responses with strategy, worker and timing hidden. The listeners used the original question, notes, held-back criteria, and a separate transcription of the return audio. This is a development study on two synthetic voices. The ten turns within each call share history.

| Policy and worker | Useful / offered | Useful under 500 ms | Median caller gap | Drafts | Submitted / released speech units |
| --- | ---: | ---: | ---: | ---: | ---: |
| Combined, LiveKit | 19/20 | 3 | 663 ms | 116 | 1,121 / 960 |
| Joined, LiveKit | 15/20 | 0 | 740 ms | 117 | 1,415 / 1,171 |
| Combined, Pipecat | 18/20 | 1 | 834 ms | 122 | 1,280 / 1,072 |
| Joined, Pipecat | 15/20 | 2 | 831 ms | 110 | 1,245 / 1,104 |

The control got **37/40** right and **4/40** right in time. The candidate got **30/40** right and **2/40** right in time. On matched questions it lost seven useful answers and gained none. For timely success it lost four and gained two. Neither policy started early. All six timely starts passed the louder onset test. Moving the caller end by ±20 ms retained all four control successes and one of two candidate successes. The other was at 490.7 ms. Median / p95 measured across each policy were 761 / 1,105 ms for the control and 787 / 1,100 ms for the candidate.

## Where the failures came from

* In the [first set](joined-1-1/turns.json), one worker heard the correction to four people as the start of “for how many”. It later repeated the old number. The other heard four but assumed each person was buying a mug. An extra syllable spoiled another opening. The control gave 20 useful answers and the candidate 16. [Matched pairs](joined-1-1/paired.csv) · [Events](joined-1-1/activity.csv)
* In the [second set](joined-2-1/turns.json), the change of vegetable to onions failed on three of four paths, along with the later recall. Four replies audibly said “bunions”. Three other replies hedged about a live broadcast before correctly giving the recording day. Control and candidate gave 17 and 14 useful answers respectively. [Matched pairs](joined-2-1/paired.csv) · [Events](joined-2-1/activity.csv)
* Each policy received 47 primary ends with seven continuations and 40 confirmed requests. There were 39 manual requests in the control and 45 with joining. The logs showed no canceled delivery or speech retry. Synthesis was the last prerequisite on 32/40 control and 36/40 candidate offers. Starting a private text request only helps if it is still usable and its audio is ready. [First stages](joined-1-1/diagnostics/summary.csv) · [Second stages](joined-2-1/diagnostics/summary.csv)

The [first](joined-1-1/summary.json) and [second](joined-2-1/summary.json) ledger windows total $0.606936 for combined and $0.653094 for joined, including reservations. Validation separately reserved $0.32 for return transcription. No credit was given for unreleased speech. The [cost report](../COSTS.md) describes the limits of these estimates.

