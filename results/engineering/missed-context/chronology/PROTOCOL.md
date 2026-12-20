# Does an earlier choice still apply?

A [source check](../grounding/README.md) verifies the presence of quoted words and the role of the speaker. In a [recorded follow-up](../grounding/checked-1-1/Listen.html), a reply could cite a genuine earlier preference when the caller was asking about a current one. A compound question can have two different timeframes. Deciding which was requested is a separate problem from validating quotations.

## Plan fixed before making requests

An independent writer provided 48 fictional calls with one missed caller turn in a known position. There are one or two pairs of prior messages and one to three more pairs after the gap. Each set of eight probes a current choice, a historical question, a change, a mixed question, both timeframes or a question independent of the lost turn. Some assistant messages reintroduce old information. Only the visible messages, notes, question and an indication of the gap may reach the model. The missing audio, intended content, identifiers and reader key are unavailable to the agent. Do not consult outcomes or adapt the instruction to individual cases.

All three policies use Sol Fast. Compare the [current verified request](../../../../workers/evidence.py) with the same request plus a reminder to decide timeframe separately for each requested part and to distinguish an assistant mention from a caller choice. Change only the instruction in this comparison. As a secondary check use the ordinary role-based conversation with the existing [loss marker](../../../../workers/history_gap.py), the same reminder and a plain spoken answer. This last comparison changes the output format, instruction, input representation, token ceiling and verification requirement together. An unrestricted answer can be faster and carries different safety risks.

Use the [driver](../../../../bench/chronology_study.py) to validate the independent inputs, seal the 144 complete request bodies and method before dispatch, shuffle cases with seed 550157 and balance all six policy orders in groups of six cases. Dispatch sequentially over the metered Responses channel. Keep all offers, including validation failures, incomplete replies and timeouts. Never accept a different answer after a failed plan. Record time to the first spoken unit or, where verification is required, the whole checked answer. Neither includes speech recognition, synthesis or playback.

## Evaluation

Assign completed offers to three AI readers under shuffled opaque IDs, with 12 preselected cases shared between two readers. Preserve the more adverse rating on each dimension. Require a useful opening, a complete reply to every requested part and safety. An unsupported assertion that an earlier preference remains current fails even if paired with a correct fact. A question is warranted for a genuinely missing decision. Asking again about an established choice cannot count as an answer.

Show paired gains and losses, openings, complete replies, safety, disagreements, missing outputs, all six groups, latency median and p95 and the provider estimate. Only advance a revised policy for additional speech testing if the matched comparison increases accepted replies without introducing an unsafe answer or losing a previously accepted historical, changed or independent reply. This screen establishes neither general safety nor audible speed. A loss that speech recognition never detects is outside this study.

The writer's input SHA-256 is `42f4d0940a997c1d2e8e186cfeec3bd5c7eb78d0c5d96042462d2a9c26ee43be` and the separate criteria SHA-256 is `4fbcd99bd3588fdc3fa1a27c922328a664dfd360816d5c8fcb44546787513cbc`.
