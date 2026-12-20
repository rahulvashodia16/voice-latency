# Caller audio for the voice tests

The [three-provider study](../../results/cloud/README.md) reuses the existing recordings below. Only the source audio and the optional background notes enter the live call. No speech model runs on the Mac in this mode. Use the commands in that study to reproduce the cloud calls.

- **visitor-cloud** contains the caller side of a previous OpenAI Realtime conversation about a houseplant. The three long questions are a regression test.
- **continuation** is one unedited question from a separate OpenAI Realtime call about woodworking. A 792 ms pause between the description and the question previously triggered an early reply. The recording retains the pause. Both development sets are distinct from the new, interactive SIP conversations.

The files here belong to the evaluator. Both frameworks get only live audio through the room and the optional background notes of the person starting the call. The on-device server rejects preset history and recorded benchmark modes. The agent does not read the caller manifest, filenames, transcript, timing marks or expected answers. The same production path handles the recording and an actual microphone.

- **conversation** uses the eight spoken questions from the earlier cloud rehearsal. macOS Samantha reads the caller lines at 171 words per minute. There is one interruption, about 0.9 seconds into the sixth answer. The two workshop facts in the notes simulate information a receptionist would be given. They are sent as optional context. This set guided development.
- **pause** has three synthetic questions with internal silences of 520, 430 and 380 ms. Use it to hear the tradeoff between answering quickly and waiting through hesitation.
- **transfer** uses the macOS Daniel voice for a ten-turn conversation at 168 words per minute. It tests the quality and timing of each model variant on the same new task. Read the [adapter experiment](../adapter/README.md).
- **parcel** uses the macOS Rishi voice for another ten questions at 167 words per minute. This was set aside for the second adapter comparison. The courier is fictional. The agent sees the three supplied facts through the same notes field as a microphone user.
- **public** contains the 31 independent public questions selected before evaluating the agents. Run with `--separate` to launch a new conversation per recording. No notes are supplied. Keep the repeated question about the time. The two clips are different recordings, and a short reply about the lack of live access is a legitimate outcome.

## Public audio attribution

[Pipecat AI, STT benchmark data](https://huggingface.co/datasets/pipecat-ai/stt-benchmark-data/tree/ea9d721efd21d6a15d7956f804070ac560936fda), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The manifest identifies each source by sample ID and zero-based row. From the 1,000 records in the train file, 33 questions ended in a question mark and lasted between one and 6.5 seconds. Two that named individuals were set aside before the first run. The 31 recordings retain their original pauses and background sounds. We peak-normalized each to 0.78, stored it as 16 kHz mono FLAC, and resampled it to the caller rate for playback. The source file SHA-256 is `8888634e74784d26f2dce6a21d77af58280b94032d685b98b1fac172c1bfa7ce`.

The reference marks were assigned from the speech spectrograms before agent playback. They estimate the last speech sound, excluding trailing noise and clicks. The public manifest SHA-256 is `9e2464b892e5035866935f7746c1599077d46e1677c10c2db749c870ae31fb47`. The sample covers selected English questions and cannot establish performance on all real calls. No claim about who recorded each clip is needed.

An independent pass over the source file confirmed 33 candidates, the exclusion of zero-based rows 561 and 717, and the IDs, transcripts, sample counts and normalized PCM of all 31 clips within one 16-bit count. The original LiveKit run stopped after six saved calls. Running with `--resume --separate` kept those six and collected the rest. No completed result was replaced.

## Reproduce

After `make setup-local`, run from the project root. Choose new output directories for each run. The browser runs in a temporary isolated profile with muted sound and an injected audio source. No microphone permission, phone line or provider account is needed. Use only one timed run at a time.

```sh
.venv/bin/python -m bench.device bench/callers/conversation/input.json runs/conversation --concise --eagerness balanced
.venv/bin/python -m bench.device bench/callers/pause/input.json runs/pause --eagerness low
.venv/bin/python -m bench.device bench/callers/public/input.json runs/public --separate
.venv/bin/python -m bench.device bench/callers/public/input.json runs/replay --separate --concise --eagerness balanced
.venv/bin/python -m bench.device bench/callers/public/input.json runs/trained --separate --concise --eagerness balanced --tuned
.venv/bin/python -m bench.device bench/callers/parcel/input.json runs/parcel --concise --eagerness balanced
```

The `--concise` flag adds the live demo’s spoken delivery guidance. It places no limit on words or tokens. Use `--tuned` in the browser or `--adapter bench/adapter/conversations.gguf` on the telephone route for the multi-turn fine-tune. The CLI uses the original weights by default.

For the optional isolated SIP route, follow the SIP setup in the [project instructions](../../README.md) and add `--sip`. Use `--eagerness high`, `--eagerness medium` or `--eagerness low` with identical audio to compare settings.

Each call saves a stereo FLAC and diagnostic JSON. The evaluator aligns the reference to the recorded left channel by cross-correlation and checks the waveform match. It takes the first new speech region in the right channel after the start of that caller recording. An earlier answer that is still playing when a caller interrupts does not count as a new one. The gap is `(first − end) × 1000 / rate` in milliseconds. A negative value means overlap. A missing onset is null. Review the sound and answers separately before counting useful replies. Never subtract the network, recognition or silence detector time.
