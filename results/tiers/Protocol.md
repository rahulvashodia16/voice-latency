# Processing tier experiment

This is a development comparison. The original [evaluation rules](../cloud/PROTOCOL.md) still apply. The original inputs and scores are preserved.

## Text test

Run all 31 public LiveKit transcripts and all 10 telephone parcel LiveKit transcripts from v23. Each profile gets the same Deepgram final, fixed prior conversation and original background. Keep recognition errors. Use one warm Responses WebSocket with no simultaneous timed requests. Shuffle the questions and rotate the profiles in blocks of eight with seed 6219. Keep the repeated question and all failures.

Use Luna on Standard and Fast, Sol 6.2 and Astra 6.2 on Standard, Fast and Ultrafast. Set reasoning to none on Luna and low on Sol and Astra. Keep the same instructions, low verbosity and 256-token limit. Save actual tier and model, first visible token, first phrase accepted by the speech splitter, completion and token counts. Time starts at the request, after connection and reservation. Compare both paired directions and the median and nearest-rank p95. A text time is never a call time.

Grade against the original caller's intent, including each requested part. Give credit for a specific necessary clarification or honest limitation when information is unavailable. An irrelevant answer, unnecessary clarification, made-up capability, echoed question in place of a responsive opening, or missing response fails. Record wrong hearings separately. Show the same answer only once per question for review with the profile hidden.

## Voice test

Replay the full ten-turn parcel conversation with new live agent histories and recorded caller audio. Use both workers, overlap, high eagerness and the same PCM input. Compare both Luna tiers, the quickest 6.2 family on all three tiers, and the other 6.2 family's best paid tier if budget permits. Rank the 6.2 families by the lowest median first-phrase time. Use the faster viable profiles for local SIP checks. Keep the pause classifier on Luna Standard for every call. No model receives the questions in advance. Score actual received audio against the caller as in v23, including failures. Publish separate results for SIP and WebRTC.

## Call order

Before placing the first audio call, expanded the WebRTC comparison to all eight profiles. Use seed 6219 to shuffle the full profile list once. In order, run Astra Standard, Sol Fast, Astra Fast, Luna Fast, Luna Standard, Astra Ultrafast, Sol Standard and Sol Ultrafast. Alternate which framework goes first, starting with LiveKit. Run calls one at a time and use a separate Nova-3 pass on each receiver track. The first call includes a cold room startup. All measured turns begin after the room connects. Do not repeat calls to improve a poor score. A failed start is recorded separately.

Select one tier per model for the SIP comparison by the number of useful browser replies below 500 ms. Break ties by total useful replies, then lower median latency. Include Luna Standard as the original control even if a different Luna tier wins. Use the same local authenticated SIP test and both workers. This selection is for diagnosis, separate from the original held-out evaluation.

## Recognition diagnostic

An exploratory check after the main text screen replays every input whose recognized wording differs from the original after lowercasing and removing characters outside a–z and 0–9. Seven questions qualify, including a harmless contraction change. Replay every profile once with the last user message replaced by the reference wording and leave all previous messages untouched. Compare answer quality to the unedited 56 requests. This checks sensitivity to recognition errors in a separate session. The audio trials receive only recorded speech. No corrected input contributes to the call results.

## Expanded phone controls

Before placing any SIP call, the WebRTC results showed a material tier gain on Astra, different rankings between the two workers on Luna and enough remaining budget for within-model controls. Keep the browser selection rule above for discussing the leading candidates. Include **all eight profiles** over SIP to compare each paid tier directly with its own Standard baseline. Reverse the WebRTC profile order and which worker goes first for each profile. This adds paired controls without dropping any planned comparison. Every session uses the same ten questions, background facts, local authenticated PCMU bridge, short buffer and high eagerness. There is one call per worker, connection and profile. Never pool SIP and WebRTC to claim an overall latency target.
