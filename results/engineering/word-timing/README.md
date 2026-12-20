# Does a word timestamp prove the caller has finished?

**No.** In 18 of the 28 exact regional English transcripts, the final word's reported end was earlier than the marked speech end. An early timestamp alone cannot tell a clipped word from a complete one. Even a later timestamp cannot prove that the provider recognized a last correction.

[Measurements](timings.csv) · [All groups](summary.csv) · [Input hashes](sources.json) · [Calculation](../../../bench/word_timing.py)

These are 31 earlier human recordings and 20 synthetic development turns, each sent to three Flux systems. The source audio hashes match the [original captures](../../../bench/recognition.py). For the human recordings, the differences below use the last nonempty primary end. Negative means earlier than the supplied speech mark. Each of the two recognition clocks starts with 400 ms of leading silence plus any connection pre-roll. Arrival time uses the local monotonic clock, with leading silence already removed. Sender slips may affect response time. The marks are operational estimates.

| Human recordings | Last word earlier | Median word offset | Window earlier | Median window offset |
| --- | ---: | ---: | ---: | ---: |
| Regional English | 20/31 | −60 ms | 2/31 | +190 ms |
| Regional multilingual | 25/31 | −140 ms | 0/31 | +180 ms |
| Global English | 25/31 | −100 ms | 0/31 | +340 ms |

The audio window indicates how much signal reached the decoder. For the two short regional English windows the speech mark was up to 40 ms later and both transcripts still had the right words. The seven split recognitions across the two synthetic voices remain in the detailed file. In those rows, using only the **last** end cannot diagnose the safety of the first end.

For an earlier endpoint with sustained speech still unaccounted for, keep listening for a continuation. A late period of quiet cannot establish what was said. These data give no justification for using the last word as automatic clearance to speak. They measure [Flux](https://developers.deepgram.com/docs/flux/quickstart) on development input. A separate [prerecorded transcription](https://developers.deepgram.com/reference/speech-to-text/listen-pre-recorded) has its own timing and must be evaluated independently.

