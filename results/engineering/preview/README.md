# Can the private decoder keep up?

The [assisted worker](../../../workers/assisted.py) sends every microphone packet to the primary recognizer. A second, disposable copy feeds the local preview. The preview can start a private text draft. Only primary recognition and a pause can release an answer. If the decoder misses its eight second startup timeout or fills a four second queue, that call continues with primary recognition alone.

## Stress on the Mac

In a [cold process check](../asr-startup.csv) we sent the same 5.4 seconds of PCM to a local sink with no network delay. The two extra stress runs in `startup-pressure-02` preserved the primary PCM digest. The sink opened in 9.19 ms with the larger preview and 13.93 ms with the smaller one. The larger one hit the buffer limit. The small decoder loaded in 3.36 s and dropped three stale events. Neither provided a fresh transcript. The [first seven runs](../RECOGNITION.md#start-the-optional-decoder-without-blocking-the-caller) include the comparison with sequential startup and the quiet run.

We then allowed 30 seconds for startup **before** feeding each block. Each block held the same ten development utterances sent in 20 ms packets with 500 ms of leading and at least 1 second of trailing silence. The two thread settings took turns going first, with the latter two blocks reversing the clip order. Timing uses the intended playback clock. See the actual send slips before attributing any difference to the decoder.

| Decoder setting under load | Child CPU including startup | Whole request ever seen | Before speech end | Stale events dropped |
| --- | ---: | ---: | ---: | ---: |
| Three threads | 95.79 s | 2/20 | 1/20 | 33 |
| One thread | 45.34 s | 1/20 | 0/20 | 35 |

The single thread used less CPU. Neither setting reliably kept up. Median one-minute host load ranged from 73 to 120 across blocks. This was uncontrolled contention. The worker's thread setting is unchanged. [Block summaries](thread-load-01/summary.csv) · [Per-turn readings](thread-load-01/turns.csv) · [Input hashes and schedule](thread-load-01/plan.json) · [Recorded driver](thread-load-01/driver.py.txt)

A [second test](context-load-01/summary.csv) kept one thread and changed the private decoder's pause after a question from 176 to 560 ms. Neither setting saw a complete matching request in 20 attempts under heavier load. [Per-turn readings](context-load-01/turns.csv) · [Schedule](context-load-01/plan.json) · [Driver](../../../bench/preview_threads.py)

These tests look for a normalized full-request match in a single decoder event. They omit the primary recognizer, provider calls, the planner that can join a sentence prefix and a suffix, and the return path. They measure potential head starts only.

## Do more aggressive joins help?

In the [replay of 240 development offers](../development/prefix-expanded.csv), 226 had worker traces. Four split, and eight used additional recognition evidence. For the remaining 214 requests, the final primary wording could be seen before the nominal speech end in 131 cases using raw readings and 139 after the current sentence join. Three broader rules advanced **zero** matching opportunities by at least 75 ms each compared with the existing join. An actual matching request started before the nominal end in 85 cases. This suggests that scheduling and capacity deserve attention even when the text is already available.

The [replay](../../../bench/prefix_replay.py) checks against the final wording only after reconstructing each alternative. It does not prove the final wording was correct. The actual request count includes selection fallbacks. For a separate intervention in the admission policy see the [draft pacing study](../development/pacing/README.md).

## Start the recognizer during framework import

We tested an isolated prototype that launches the real v2 decoder while the framework imports. Each worker and condition ran in a fresh process. Four development utterances ran on both workers with opposite order for the two conditions. A local sink stood in for the primary service. The reproduction denied network connections. Both modes used the same input and retained the normal preview age checks. The source bundle, proposal digests and PCM hashes appear in the [plan](startup-plan.json) and [per-run observations](startup.csv).

| Within-pair median change, parallel minus current | Primary starts | Preview connects | First preview text | Pairs with earlier text |
| --- | ---: | ---: | ---: | ---: |
| LiveKit | +2 ms | −1,421 ms | −20 ms | 2/4 |
| Pipecat | +113 ms | −582 ms | +158 ms | 1/4 |

The primary received the full byte sequence in all 16 processes. Starting earlier prevented all four stale update discards. It yielded 88 fresh updates compared with 87. The endpoints here are process-relative. The experiment includes worker imports and fixed input pacing. It excludes network recognition and caller return. Connection readiness alone provided too little evidence to justify a change that could slow primary admission. The prototype remains offline under `.local/work/hr-warm-start/proto`. The local driver and guarded sink are in `.local/work/boot-lab`.


## Repeating the comparison under lighter load

With the same ten questions in each direction, both thread settings matched six of 20 full requests. Both first matched four before the annotated speech end. Three threads had six available by 120 ms after the end compared with four for one thread. The three-thread processes used 99.36 seconds of CPU including startup against 50.78 seconds for one thread. Each timing stream was paced in real time. No stale updates were dropped and all four blocks were enabled. The median host load ranged from 7.54 to 8.59, and the largest scheduling slip was 8.78 ms. The worker retains three threads. [Observations](thread-quiet-01/turns.csv) · [Summary](thread-quiet-01/summary.csv) · [Plan](thread-quiet-01/plan.json) · [Source](thread-quiet-01/methods.zip)

## Refreshing a queued transcript

We tried refreshing the audio snapshot for a waiting periodic decode, before that job started. The scheduler retained the true sample number. Drops in energy, silence and segment changes blocked a refresh. The test kept a single decoder thread and paced the same speech in both directions.

The change refreshed 25 started jobs over two treatment blocks. Earlier matching text by 75 ms or more occurred once, and a delay of that size occurred once. Both methods matched six requests in 20 trials, with four before the speech mark and none 200 ms before the mark. One earlier match and one loss canceled out. The count available by 120 ms fell from five to four. This result does not support a live change.

An initial instrumentation run stopped before recording a block because the installed voice activity model supplied its one confidence value as an array. The logger now extracts the single scalar. [Regression test](../../../tests/test_preview_refresh.py) · [Plan](refresh-01/plan.json) · [Source](refresh-01/methods.zip) · [Queue counts](refresh-01/summary.csv) · [Per-turn matches](refresh-01/paired.csv) · [Comparison](refresh-01/comparison.csv)

## Keeping a paused question together

The preview recognizer was discarding each audio segment after 176 ms of quiet, regardless of the words. In two recordings of the same script we kept that private window for 560 ms, the delay already used for a statement by the standalone adaptive recognizer. The microphone, periodic previews, model, three decoder threads and blank retry stayed fixed. The primary service and any permission to speak were absent. Each conversation played forward and in reverse question order with both settings.

| Conversation and quiet | Exact by the end of processing | First exact before last caller sound | Exact available by +120 ms | Canonical edits | Child CPU |
| --- | ---: | ---: | ---: | ---: | ---: |
| First, 176 ms | 6/20 | 4/20 | 6/20 | 88 | 98.35 s |
| First, 560 ms | 8/20 | 6/20 | 8/20 | 52 | 124.52 s |
| Second, 176 ms | 8/20 | 8/20 | 8/20 | 80 | 96.03 s |
| Second, 560 ms | 14/20 | 13/20 | 14/20 | 38 | 117.60 s |

The improvements in final matches come from **four recordings of three distinct questions**, each recording repeated twice. The second request improved on both voices. The first and fifth improved on the second voice. Neither direction lost an exact match. No stale updates dropped. The longer context cost about a quarter more CPU. Independent validation needs to check whether longer retention blends adjacent turns, delays canceling the wrong draft or simply adds work for a request already correctly heard by the primary.

[First conversation](context-quiet-01/turns.csv) · [First schedule](context-quiet-01/plan.json) · [First summary](context-quiet-01/summary.csv) · [First method](context-quiet-01/methods.zip) · [Second conversation](context-quiet-02/turns.csv) · [Second schedule](context-quiet-02/plan.json) · [Second summary](context-quiet-02/summary.csv) · [Second method](context-quiet-02/methods.zip)

The [boundary experiment](boundary/README.md) exposed mixing at 320 ms. A [selective extension](selective/README.md) recovered eight intact word sequences while avoiding that failure on the same scripts. Both readers still mixed every 96 ms pair.
