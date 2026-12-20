# Can an earlier draft supply the identical opening?

**Keep a single speculative synthesis slot.** A broad rule added 26 submissions to 82 already observed for a projected $0.2358 more. Only one of 49 traceable calls had an estimated wait after the actual release that could shrink, by 107 ms. This is a private worker-clock simulation and cannot measure the time of speech at a caller.

[Coverage](coverage.csv) · [All replay decisions](replay.csv) · [Aggregate rows](summary.csv) · [Speech pipeline](../../../../workers/adaptive.py)

The screen checked 300 planned development turns, including ten without recordings. Of 290 recorded offers, 276 had uniquely attributable results. The comparable group contains 60 cloud offers using the same adaptive source as the five-way comparison, 59 attributable and 49 with clean timing across the required stages. Other calls have different versions or use local synthesis. Keep them separate.

In the comparable group, eight exact phrases were available in a prior draft before the final matching request started. Fourteen appeared before the matching first token, four of those at least twice. Only two had already been synthesized by first token. In the 13 earlier matches with clean timing, no competing phrase had used a voice slot at that moment. Availability and admission dominated the number of slots.

The [replay](replay.csv) feeds partial recognition and generation events in order. A proposal cannot access the final selection, time of speech end or target answer. The analysis then attaches later worker events. Only the identical phrase in the same epoch counts. A 10 ms dispatch delay allows newly stale work to be canceled. An agreement rule proposed three private requests and dispatched one, with no net extra request after removing work that would later be duplicated. That choice moved one simulated dependency by 185 ms. None had less waiting after the observed release. A second slot offered solely to a current draft did nothing.

The screen assumes fixed downstream observations and does not model service pressure or a changed release decision. A release can depend on readiness itself. These are opportunity estimates. No earlier answer was substituted into any recording. The local scripts and four synthetic checks are in `.local/work/hr-same-opening`. Replaying the scripts reproduced these three CSV files byte for byte.
