# Asking the right question out loud

**Changing only the instruction left all eight genuinely ambiguous pier questions unanswered correctly.** All eight replies guessed the pier. When the caller spelled a correction, all eight used the corrected name. We kept the revised instruction experimental.

[Plan](PROTOCOL.md) · [Luna audio](clarify-luna-1/Listen.html) · [Sol audio](clarify-sol-1/Listen.html) · [Written comparison](../GENERATION.md#clarify-only-when-the-answer-depends-on-the-hearing)

One new six-turn macOS Daniel conversation went to both workers with a shared paragraph of fictional boat hire notes. The candidate changed only the spoken decision instructions. It did not turn on the separate name lookup or change the primary transcript. Two blinded AI listeners each heard 24 responses in mixed order, using the source question, notes, original criteria and independent return transcription. These are dependent repetitions of the same voice and script. Changing profile also changed call time and listener.

| Model and instructions | Useful, LiveKit / Pipecat | Useful under 500 ms | Measured | Median / p95 | Drafts | Voice units submitted / released | Estimated calls |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Luna Standard, existing | 3 / 2 | 1/12 | 11 | 1,083 / 1,174 ms | 59 | 697 / 537 | $0.169 |
| Luna Standard, revised | 3 / 3 | 0/12 | 12 | 988 / 1,111 ms | 63 | 583 / 583 | $0.148 |
| Sol Fast, existing | 3 / 3 | 0/12 | 12 | 897 / 1,103 ms | 60 | 481 / 481 | $0.249 |
| Sol Fast, revised | 4 / 4 | 0/12 | 11 | 1,000 / 1,619 ms | 65 | 503 / 460 | $0.267 |

Each worker had six offers per row. Rates count every offer including silence. No early starts were detected. The sole timely answer, 412.7 ms, remained timely at the louder return threshold and with a ±20 ms shift. The Luna candidate gained one useful answer and lost none. Sol gained three and lost one. [Luna pairs](clarify-luna-1/paired.csv) · [Sol pairs](clarify-sol-1/paired.csv) · [Luna costs](clarify-luna-1/summary.json) · [Sol costs](clarify-sol-1/summary.json). The separate validation pass reserved $0.16 for return transcripts.

## What the clocks and audio showed

* The names Tide and Tied sound alike. Both rentals include life jackets. Only two of eight answers made the shared benefit clear. All six others said yes but fell short of the original reference. The Sunday question required the available alternative too. Three otherwise accurate answers omitted that detail. These criteria are stricter than a simple yes or no. The two [sets of](clarify-luna-1/turns.json) [judgments](clarify-sol-1/turns.json) include individual reasons.
* Three Sunday answers gave the unavailable and available options using the same spoken sound. One separate Sol answer repeated a syllable. The automatic audit alone would not identify those problems.
* Four primary splits occurred on the spelled correction, with no second audible reply. The continuous dialogue assessment allows a successful joined correction. The independent study’s single-final requirement still applies to its isolated questions. [Luna activity](clarify-luna-1/activity.csv) · [Sol activity](clarify-sol-1/activity.csv)
* One Luna control and one Sol candidate were silent. Both had speech beyond the decoder window and no subsequent words in a second primary final. On Luna the model already had the correct answer to the colour question. The microphone had progressed 140 ms beyond coverage at selection. An [acoustic veto](../continuation-check/README.md) prevented playback.
* A reconstruction using the earlier previews found a second problem. On seven of eight pier questions, allowing a single alternative hearing would spend it on a nearby word such as “peer” versus “beer”, leaving no place for the name distinction. The remaining recording could surface the name pair with the optional pronunciation feature. Neither the written study nor these calls prove what a changed recognition input would do.

