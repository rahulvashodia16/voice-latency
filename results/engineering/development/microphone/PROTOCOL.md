# Does the virtual microphone deliver the entire recording?

Two neutral compatibility tests had a short mismatch around the start and end of transmitted speech. A missing sound can matter even if the end alignment passes. [The no-cost test](../../../../bench/mic_integrity.py) compares the existing simulated microphone with an otherwise identical graph that stays connected to a repeating source of digital zero. The change is confined to the virtual source. There is no live input, speaker playback or service request.

## Fixed comparison

Run eight independent Chromium calls through the same app with local RTC echo. Play two different nonperiodic, bounded signals made from seed 719238 in each. Each signal contains no silence at either edge, stays below full scale and has a length not divisible by the 480-sample transport frame. Use original, candidate, candidate, original, candidate, original, original, candidate. Save the two simulator programs, clip hashes, schedule and method digests before calling. Retain all failures.

Align each original waveform by cross-correlation against the left channel within the existing search window. Count every sample including leading and trailing samples. Accept at most one PCM16 count of quantization error. Count differences, quiet holes, matched spans and recorder discontinuities separately. An intact result has no differences beyond tolerance, no missing calls and no clock gaps. An apparent improvement still needs speech and multiple calls. No result changes earlier scores or permits scoring through a clock discontinuity.

## Extension after neutral comparison

The neutral comparison found first-clip mismatches on all four original calls and none on the four continuously connected calls. Run the same order with previously exposed human speech, no paid provider and no recognition. For the first two calls use the first two recordings from [direct requests](../../../../bench/callers/requests-plan.md) in the recorded order. For each subsequent pair use the next two. Resample once with the ordinary loader. Pass the unmodified float samples to the mock microphone. Compare to the quantized reference at the saved whole-clip correlation offset. Also evaluate the same signal through the independent [matching run diagnostic](../../../../bench/mic_delivery_audit.py). Keep original alignment and all failure indicators. Judge first and later prompts separately.
