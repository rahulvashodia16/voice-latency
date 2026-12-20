# Starting a private answer from two partial transcripts

[Scenarios](summary.csv) · [Changed requests](changes.csv) · [Eligible calls](sources.csv) · [Offline comparison](../../../../bench/overlap_words.py) · [Proposed scheduler](../../../../workers/join_previews.py) · [Live comparison plan](../../joined/PROTOCOL.md)

A fast local recognizer may hear the next word while the primary recognizer has a better beginning. The optional scheduler can keep the primary wording and append one or two words from a local question after a unique exact overlap of at least two words. It also skips some superseded prefixes and prioritizes fresh progress. It spends only private drafting slots. The actual primary must still select the same complete request and pass all release checks. A disagreement can invalidate a draft.

The [development replay](../pacing/README.md) has 181 usable final prompts across 200 earlier offers. It excludes ambiguous matches, changed evidence, logged hearing hints and missed recordings. The results below compare the original scheduler to the combined scheduling change, labeled `Conservative` in the tables. Each simulated lane stays busy for its full stated duration. Times are relative to the scheduled end of the caller recording. No model runs during this replay.

| Draft cap | Lane time | Starts, original → proposed | Matching before −200 ms | Matching before end | ≥75 ms earlier / later |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | 0 ms | 837 → 788 | 32 → 39 | 99 → 105 | 22 / 5 |
| 8 | 350 ms | 852 → 806 | 32 → 39 | 99 → 105 | 23 / 5 |
| 8 | 550 ms | 835 → 800 | 33 → 39 | 97 → 104 | 24 / 5 |
| 8 | 800 ms | 803 → 769 | 30 → 35 | 92 → 99 | 26 / 10 |
| 8 | 1,000 ms | 788 → 757 | 24 → 33 | 87 → 90 | 30 / 14 |
| 6 | 350 ms | 784 → 750 | 24 → 33 | 77 → 87 | 27 / 4 |
| 4 | 350 ms | 620 → 602 | 5 → 14 | 59 → 69 | 21 / 5 |

In all seven scenarios the proposed worker and the offline implementation agreed on every replayed result. Every final request stayed identical. This check cannot show that a predicted continuation is right, a provider will finish sooner, or an earlier draft improves a listener's answer. The 23 gains and five losses with a 350 ms lane also cover changes that do not cross speech end. No row earns a timing or content score here.
