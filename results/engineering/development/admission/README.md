# Which private guesses can we skip?

[Replay script](../../../../bench/draft_admission.py) · [Per-scenario counts](scenarios.csv) · [Every changed timing, refusal or draft count](changes.csv) · [Coverage](coverage.csv) · [Tests](../../../../tests/test_draft_admission.py)

This is a scheduling simulation. It holds the final request fixed and uses the [prior pacing screen's inputs, eligibility and lane assumptions](../pacing/README.md). There are 181 eligible development turns out of 200 offers, including repeated scripts. A goal is to start the eventual request before the nominal last sound while avoiding redundant guesses. Only the [full call evaluation](../../PROTOCOL.md) can show a useful reply reached a caller in time.

| Rule, with an eight-draft cap and simulated 350 ms lane | Starts | Before speech end | At least 75 ms earlier / later than current |
| --- | ---: | ---: | ---: |
| Current planning | 852 | 99 | — |
| Skip a primary prefix after a longer local reading | 835 | 100 | 2 / 0 |
| Pace rapid revisions according to phrase length | 825 | 95 | 3 / 12 |
| Pause 250 ms between weak changes while the primary is active | 761 | 93 | 11 / 29 |
| Allow one extra matching extension to use part of the reserve | 860 | 101 | 2 / 4 |
| Skip a prefix and allow the extra extension | 845 | 101 | 3 / 4 |

The skip rule considers only a literal prefix ending at a word boundary with a recent longer decoder reading and weak primary evidence. Strong primary evidence, a real pause or final selection can still make the shorter reading important. At all seven simulated budgets and occupancies, skipping prefixes reduced starts without a measured delay to the selected request. At the default cap, the effect on early coverage was zero to three extra turns. The other changes brought some requests forward and delayed others. These choices were explored on development traces, with no tuning on the separately reviewed speaker sets.

Keep the live study on the current planner. The replays omit actual delivery, recognition feedback, quality, provider usage, retries and simultaneous calls. They cannot price the alternatives. A candidate being available does not mean the model wrote the right answer, nor that its speech would have been ready in time.

