# Does the caller microphone match the recording we asked it to play?

**Keep the simulated microphone connected to a silent source throughout the call.** With this change, all 16 test clips reached the browser's recorded microphone channel intact within one PCM16 count. The previous graph passed six of 16. An unchanged caller-end timing rule still applies. This intervention concerns the evaluation microphone. It cannot establish a faster recognition model or better answers.

[Fixed checks](PROTOCOL.md) · [Per-clip results](probes/probes.csv) · [Neutral plan](probes/neutral.json) · [Speech plan](probes/speech.json) · [Method archive](probes/methods.zip) · [Plan and result hashes](probes/receipts.json) · [Verifier](../../../../bench/mic_proof.py)

## Where the samples went

In a neutral browser echo the first 480 input samples were absent, followed by 1,920 matching samples and a 480-sample hole. The final partial packet was also missing. The call had no detected recording gap. A separate neutral voice call had a pair of clock discontinuities, minus and plus 128 samples at the same location. The microphone advanced across them while the recorder inserted one silent 128-sample quantum. We kept that call unaligned. The worklet clock event is separate from the repeated effect at source startup.

The previous simulator connected a source only while it played a clip. The candidate adds a looping buffer containing only zeros to the virtual stream before the browser asks for the microphone. The question's samples, start command, room, return path and recorder stay unchanged. A local agent returned each block as echo. No paid service took part. The [nonperiodic probe](../../../../bench/mic_integrity.py) makes a lost sample readily detectable. The [speech probe](../../../../bench/mic_speech.py) uses the first eight previously exposed recordings from the [Pipecat AI request set](../../../../bench/callers/requests-plan.md) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Each pair was presented in the same order to both graphs. We did not select recordings by their results.

| Intact at the waveform match | Previous | Continuously connected |
| --- | ---: | ---: |
| Nonperiodic first clip | 0/4 | 4/4 |
| Nonperiodic second clip | 4/4 | 4/4 |
| First human request | 0/4 | 4/4 |
| Second human request | 2/4 | 4/4 |

All 16 speech presentations passed ordinary end alignment. Every first human clip in the original graph also had 480 extra samples between matching runs. Even a whole-waveform correlation above 0.9999 could mask the difference. None of the 16 calls had a worklet clock gap. We repeated the sample comparisons against the private raw stereo captures and verified both schedules and both simulator programs. The small test cannot rule out future clock slips. There is no new filtering of low-level audio, removal of quiet, or adjustment of caller-end marks.

## Historical check

The check is exploratory. We inspected initial mismatch totals and the seven previous timely replies before choosing the proximity measurement below. Keep all earlier scores, offers, costs and recordings unchanged. Check the same source files against all 240 offers in the two archived studies. Reject changed manifests and hash mismatches. For any one alignment, count all samples that differ by more than one PCM16 count from the original float input quantized as in the worklet. Independently inspect monotone matching runs. A jump between matches can identify an inserted quiet packet even when the original alignment passes. A region that does not match is inconclusive by itself, particularly in long sections of near silence.

For a 480-sample stretch between two matching runs, require at most one count in every inserted sample before labeling it quiet. Check the original 10 ms immediately to each side of the junction. Report whether either or both sides reach 0.003 full scale RMS, plus unmatched source peaks above 80 counts. These are acoustic diagnostics. They cannot say whether speech recognition or the listener's understanding changed. Report the number of earlier successes retaining an exact whole-clip match within quantization tolerance at the original recorded start, without replacing the original timing grades or reducing the denominator.

[All scheduled offers](archive/offers.csv) · [Counts](archive/historical.csv) · [Source hashes](archive/historical.json) · [Calculation](../../../../bench/mic_history.py) · [Matching logic](../../../../bench/mic_delivery_audit.py)

| Sample and policy, 48 offers each | Aligned | Exact at stored start | Extra 10 ms of quiet | Next to active audio | Active on both sides | Earlier timely | Timely and exact |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SLUE, combined | 46 | 11 | 25 | 9 | 6 | 2 | 1 |
| SLUE, earlier overlap | 47 | 7 | 27 | 8 | 4 | 3 | 1 |
| SLUE, text | 47 | 5 | 32 | 9 | 5 | 0 | 0 |
| HeySQuAD, combined | 45 | 18 | 20 | 4 | 2 | 2 | 1 |
| HeySQuAD, text | 44 | 18 | 16 | 3 | 2 | 0 | 0 |
| All offers, 240 | 229 | 59 | 120 | 33 | 19 | 7 | 3 |

Counts through “active on both sides” describe aligned attempts. Four aligned HeySQuAD recordings also had unmatched original samples above 80 counts. None of the seven previously timely replies had a 10 ms insertion next to active audio by this check. Only three of seven matched the entire source within tolerance. A tiny quantization difference is enough to fail that stricter check. It does not imply that the others answered a different question. Keep these historical estimates separate from new calls with the updated source.
