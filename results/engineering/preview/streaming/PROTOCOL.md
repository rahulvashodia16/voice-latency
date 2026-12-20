# Does continuous decoding produce useful words sooner?

The current preview repeatedly decodes a growing audio window. Try two privately streamed transducers that update one state per speech segment. Look for both earlier words and fewer revisions. A short reported chunk size can still leave a word waiting for later context.

## Components

* Keep the deployed private Parakeet v2, three threads and a single blank retry. Compare its current 176 ms reset and a 560 ms reset.
* Use [Nemotron Speech Streaming](https://huggingface.co/nvidia/nemotron-speech-streaming-en-0.6b) with the [160 ms int8 ONNX export](https://huggingface.co/csukuangfj2/sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25/tree/237e551abd7a411ef92d3595454d9f6ab5fe7d6c). A longer chunk can buy accuracy. Neither a model benchmark nor the configured chunk time is a measurement of full words on this computer.
* Compare [English Zipformer, 16-frame chunk and 128-frame left context](https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-26/tree/672fbf1b30579d6585301139bb363f42a0ad4a24) as a much smaller alternative.
* For both streaming models use one CPU thread, greedy search, a 560 ms reset and no decoder endpoint. Use the isolated Sherpa 1.13.0 runtime with the [NeMo symbol decoding change](https://github.com/k2-fsa/sherpa-onnx/pull/3555/files). Do not change the packages serving calls. The [model list](../../../../scripts/streaming-models.json) pins revisions, sizes and checksums. Download only the required data, keep the weights local, and consult the model cards and [NVIDIA license](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/) before distribution.

Every model receives identical unmarked, paced 20 ms microphone packets. The same Silero and energy segmenter reads 32 ms at a time. On a streaming onset send the actual last ten or fewer received blocks once, then every following block in order. No repeated audio prefix, artificial right padding, stream flush or unreceived PCM. Retain each update's triggering sample number, including the original numbers of older samples replayed on onset. All start messages and partials go through the ordinary 160 ms and 450 ms freshness checks. Keep the primary service absent. Decoder readiness, CPU, timing slips, drops and disabled trials stay visible.

## Plan

Use the 31 earlier public recordings, two ten-request development recordings of the same script, 12 name requests and 48 quantity requests. For each group, compare ordinary mono PCM and a separate 8 kHz PCMU round trip back to 16 kHz. No network telephone call. Rotate the four-arm order by group and codec. Reverse both utterance and arm order on the second pass. Use one fresh child per block. There are 111 recordings × two formats × four decoders × two orders, **1,776 scheduled attempts**. Run one group and codec at a time. The repeated recordings are paired stress tests. They cannot be treated as independent conversational turns.

Primary measure is exact stable whole-request text first received before the marked speech end using [digit and word comparison](../../../../bench/decoder_screen.py). A candidate needs to keep the correct reading in the last segment through its final emitted text. Count a missing segment or a later mismatch as a failure. Also report the corresponding mark at strictly less than +120 ms, first exact even if later revised, final exact, word edits, and gross update counts. For public PCM also compare each emitted hypothesis with the identity of the one earlier regional Flux final from precisely that recording. A private decoder can recover reference words and still disagree with the recognizer controlling an answer.

Show paired gains and losses against the current preview and the context-matched longer reset. Separate recordings, codecs, reversed trials and host load. Recheck any convincing benefit on new speech with a real primary, safety gates and caller track. No timing from this private screen can count as an audible answer.

[Replay](../../../../bench/stream_comparison.py) · [Child](../../../../bench/stream_preview.py) · [Stream tests](../../../../tests/test_stream_preview.py) · [Scoring tests](../../../../tests/test_stream_comparison.py)

## Clarification before any trial

A late, fresh revision counts. The 450 ms test is the age of the audio at consumption, independent of elapsed time from file end. Include delivered updates through the trailing second, so the long reset cannot preserve an early match by discarding a later correction. Log both the triggering sample and the sample count already sent when the worker accepted the event. Only coalesced, delivered nonempty text updates reach the scorer. Track dropped messages separately. A stopped decoder cannot earn a stable or final match. It retains earlier observed hits in the diagnostic counts. A start which never reached the worker cannot establish a segment boundary in these observations.

