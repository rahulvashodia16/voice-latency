# Can a short phrase reach the caller sooner without losing a condition?

The [text result](README.md) supports a speech trial. The [previous voice comparison](../spoken-output/README.md) showed different preparation times and conditional waits. Test those two factors together in fresh synthetic dialogues. This is development evidence.

## Matched dialogue calls

Use two previously unused ten-request scripts by an independent writer without access to the system or earlier prompts. The first uses Karen and the second Rishi, the ordinary [renderer](../../../bench/prospective.py), an intact half-second internal pause, and no optional pronunciation changes. The worker receives just the notes and the microphone. Grade what a blinded listener can hear on the returned track with the hidden rubric and independent transcription available. Strategy, generated text, clocks and worker are concealed. The two voices can be audibly distinct.

| Arm | Answer instruction | Voice |
| --- | --- | --- |
| combined | Current policy | ElevenLabs Flash |
| values | Short values allowed | ElevenLabs Flash |
| phonon | Current policy | Local Phonon |
| local-values | Short values allowed | Local Phonon |

Keep assisted primary recognition, regional English, the private v2 blank retry, Luna Standard, high eagerness, manual ending with all guards, isolated browser PCM and ordinary streaming playback fixed. No alternative word prompting switches, standby streams, hidden waits, adjustment of endpoint confidence or complete-phrase buffering. Cross both workers and all four variants, for 160 planned offers, retaining all failures. Use seed 64102 with the arms in table order for the first script and reverse order on the second. Do not adjust settings between scripts.

The primary contrast compares values with combined. The other three natural comparisons show how the change transfers to a local speaker and how the two speakers compare under each instruction. Report each script and worker as well as totals. Check [the caller rule](../PROTOCOL.md), usefulness, early speech, ±20 ms and louder onset sensitivity, lost units, exceptions, requested explanations, corrections and memory. Include paired changes, medians, p95s, holds and provider estimates. An improvement must include more useful timely answers without a loss of correctness or safety or added early speech. Preserve adverse results in the record. A positive screen still needs independent verification on human speech.

Input SHA-256 `7b8aafe331c14e563ca385c34ea923e73fd39fea13c75753b3e9af3115f93df7`. Review criteria SHA-256 `750fa7848936dcea4814df00988a1ccb4424c09ed195f8a8217f844bcead7a0a`. Only the counts, notes lengths and digests were available to the coordinator when setting this plan.
