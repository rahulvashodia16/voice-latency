# Would a second streaming recognizer help start the right draft earlier?

Of 31 development recordings, Nova-3 had the exact words before the nominal end on five and Flux on two. Nova had **two additional opportunities** to start a draft before that mark with the same normalized request that Flux would eventually select. Neither recognizer supplied such a match 200 ms early on any of the 31. This run gives little support for paying for both on every call.

[Paired measurements without transcripts](loaded.json) · [Capture and verification](../../../bench/interim_stream.py) · [Comparison](../../../bench/interim_report.py)

## What was measured

Each pair received the same microphone frames on two fresh regional Deepgram connections. The controller waited for both connections and sent each 20 ms block only as its deadline arrived. It added 400 ms of leading silence and two seconds of trailing silence. No manual end or finalization request went to either service. The two pilot pairs remained in the order and results. All 62 streams returned final words without a transport error. Local Deepgram reservations totaled $1.24. No OpenAI generation, ElevenLabs speech or call audio return was involved.

[Deepgram's interim result guidance](https://developers.deepgram.com/docs/understand-endpointing-interim-results) distinguishes a finalized segment from a detected pause. With [Nova-3 streaming](https://developers.deepgram.com/reference/speech-to-text/listen-streaming), the controller appended each nonempty final segment once and replaced the unfinished part with each interim. One Nova-3 request had two finalized segments. There were no observed later segments after a marked pause. Flux used its native turn events. An early reading may be revised.

| Outcome on 31 public questions | Flux | Nova-3 |
| --- | ---: | ---: |
| Final words exact | 28 | 29 |
| Word edits across 223 reference words | 4 | 3 |
| First exact words before nominal end | 2 | 5 |
| First exact words by +100 ms | 10 | 6 |
| First exact words by +300 ms | 23 | 15 |
| First exact words by +500 ms | 26 | 15 |
| Median time of last nonempty final after end | 499 ms | 657 ms |

Both recognizers produced the reference words at some point on 27 of the 31 recordings. On those pairs, Nova arrived earlier 11 times. The paired median was 47 ms later for Nova. When the target was the eventual Flux draft identity, Nova matched on 26 of 31 and arrived earlier on nine of those. Its paired median was 76 ms later. Taking the earlier of both matching readings raised availability before the nominal end from 2/31 to 4/31. By +100 ms the union still covered only 10/31. A router would not know which reading was correct at the time.

## Timing limitation

The host was under heavy load. Both streams had at least one send more than 40 ms late on 28 of 31 questions. The largest delay reached 269 ms. These numbers use the prescribed microphone clock, including late sends. The two streams share that disturbance. The data do not isolate service latency or predict real caller success. This material is development speech. No timing or transcript from the independent evaluation was used.

Regenerate the transcript-free table on the machine containing the original journal using

```sh
.venv/bin/python -m bench.interim_report bench/callers/public/input.json runs/interim-stream-01 results/engineering/interim/loaded.json
```
