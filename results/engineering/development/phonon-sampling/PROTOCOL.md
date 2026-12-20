# Does less sampling reduce repeated or missing words in local speech?

In the [short-answer comparison](../../concise/README.md), one returned reply repeated part of a workshop name. This offline screen asks whether the isolated voice can repeat or drop words, and whether those errors change with sampling or punctuation. It cannot identify the cause of an earlier call. Generation, interruptions, network timing and caller playout are outside this test.

## Matched phrases

Use the [same 24 fixed English texts](../../../../bench/flash_pauses.py) as the [Flash screen](../flash-pauses/PROTOCOL.md). Twelve ask a question with two spoken options. Twelve are control statements. Four items repeat material associated with prior delivery problems, including the sentence about a sewing machine at Willow Works. Inspect the two renditions of that statement separately after grading. Keep all items in the summary.

Compare the [local voice constructor](../../../../workers/hybrid.py) with the same constructor given only `temperature=0.0`. The installed Phonon 0.9.0 interface declares defaults of 0.3 for temperature and 4242424242424242 for the seed. Neither condition sets or searches seeds. Use one warmed instance per condition, two CPU threads, the default English voice, q8_0 weights and a 24 kHz mono stream. Check all four [model digests](../../../../scripts/models.py), package and source before starting. Both instances get the production warm-up and one extra common stream. Exclude those two streams from scoring.

For each choice question also compare the original internal em dash with a comma and space, retaining the words and their order. The punctuation transform is shared with the Flash test. It changes only unspaced em dashes between Latin letters. Statements stay unchanged. The [runner](../../../../bench/phonon_sampling.py) shuffles the item order once with seed 33841. Keep all conditions for an item adjacent. Rotate their order to balance every position within the choices and within the controls. Twelve questions at four settings and twelve controls at two settings give **72 measured streams**.

## What to measure

The isolated child uses the original `LocalAudio` and `encode` definitions from [the worker](../../../../workers/local.py). Loading just these definitions keeps provider and room dependencies out of synthesis. Use a local model path and a clean child environment. Do not download models or use a voice service.

* Timestamp the first output block, the first block with absolute signed PCM amplitude above 140 and completion of the stream including closure. Use a monotonic clock starting before requesting the stream. Stop before saving audio. Measure duration in output samples. Keep the original 24 kHz lossless file and its hash. These are readiness and generation timings on the host. They cannot count as latency successes at the caller.
* Retain the plan, starts, completions, failures and runtime metadata. Reject a failed or incomplete block and preserve the attempted directory. Never replace a started take. A changed source, take, journal, packet or reader field invalidates scoring.
* The shared packet code derives a shuffled opaque ID for each take, resamples to 48 kHz for `bench.hear` and displays the same intended wording and punctuation for every condition. Hide settings, times, rendering order and original IDs. A blinded AI listener hears every take. Mark insertion, omission, substitution and unclear speech separately. A repeated word is an insertion. Distinct intelligible pronunciations and changes of pause alone are allowed. Any flagged or uncertain word fails. Require a listening attestation and a specific note for every take.
* For each of six groups report the accepted count, each error type, and median and nearest-rank p95 readiness and completion time. Report paired gains and losses for zero versus default at fixed punctuation, and comma versus dash at fixed sampling. Positive acceptance changes and negative time changes favor the second condition. Compare the default and zero settings across all 24 original texts first. Each text appears once per setting, so the result is descriptive. Require a separate caller test before changing any live setting.

## Replay locally

From the project root, after both probe modules have been installed and the local weights are available, use a fresh trial name. Keep the printed plan digest separately. Only the numbered listening range changes between groups. Repeat the final listening command with consecutive groups through 72.

```sh
umask 077
trial=.local/work/phonon-sampling-01
panel=.local/work/phonon-listen-01
.venv/bin/python -B -m bench.phonon_sampling "$trial" plan
.venv/bin/python -B -m bench.phonon_sampling "$trial" run
.venv/bin/python -B -m bench.phonon_sampling "$trial" export --panel "$panel"
.venv/bin/python -B -m bench.hear "$panel" 1 3 --file "$panel/first-three.wav"
```

The reader copies `review.csv` to `graded.csv` inside the panel, preserving the order, header and source columns. Enter `yes` in `listened`, `yes` or `no` in each error column and a short explanation in `note`. Then create the score in a fresh directory.

```sh
.venv/bin/python -B -m bench.phonon_sampling "$trial" score --panel "$panel" \
    --dest results/engineering/development/phonon-sampling/evidence
```
