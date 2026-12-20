# Does a fixed stream offset prevent missed ends?

**Keep zero added silence.** The recognition opportunity changed with alignment, even with the same speech. At the primary confidence setting, adding 20 ms once per connection lost three early opportunities while reducing missed gates by one. No other offset reduced missed gates. Raising end confidence merits separate study.

[Design](PROTOCOL.md) · [All 456 offers](details.csv) · [Within-clip sensitivity](variation.csv) · [By source and phase](summary.csv) · [32 streams](streams.csv) · [Sealed inputs](sources.json) · [Original code](method.zip)

A gate is an optimistic opportunity to respond after a primary end, at least 220 ms quiet and no acoustic veto. An **early exact opportunity** needs one exact reading and one corresponding gate, no premature gate and a delay from zero to strictly under 400 ms. It leaves at least 100 ms of the half-second allowance for any remaining work. Earlier gates under a premature decision are failures. This test contains no answer generation or playback.

| End confidence | Initial silence | No gate | Premature | Split | Exact words | Exact and ready | Early exact | Word edits / 492 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.70 | 0 ms | 6 | 7 | 11 | 46 | 32 | 28 | 22 |
| 0.70 | 20 ms | 5 | 6 | 13 | 46 | 32 | 25 | 26 |
| 0.70 | 40 ms | 6 | 6 | 12 | 47 | 34 | 29 | 20 |
| 0.70 | 60 ms | 6 | 6 | 11 | 47 | 32 | 28 | 19 |
| 0.80 | 0 ms | 3 | 6 | 10 | 45 | 36 | 28 | 24 |
| 0.80 | 20 ms | 4 | 6 | 11 | 47 | 34 | 24 | 20 |
| 0.80 | 40 ms | 4 | 6 | 10 | 47 | 35 | 26 | 20 |
| 0.80 | 60 ms | 3 | 6 | 10 | 49 | 37 | 29 | 16 |

Each row covers the same 57 requests. At 0.70, 21 clips qualified in all four positions, 23 in none, and 13 in some. At 0.80 the counts were 17, 22 and 18. An impossible chooser with advance knowledge of each outcome could pick 34 opportunities at 0.70, 35 at 0.80 or 36 across both thresholds. The best fixed setting had 29. For actual clip-start positions of 0, 20, 40 and 60 ms within the 80 ms decoder cycle, the primary test had 5, 5, 6 and 7 missed gates respectively. Even alignment at zero missed five cases. The earlier observation of none did not replicate.

The secondary 0.80 plus 60 ms combination gained five early exact opportunities and lost four against 0.70 without padding. All three fewer missing gates came from the 31-clip public set. Its early exact count improved from 19 to 22 while the three other conversations together fell from nine to seven. The secondary comparison changes two variables, was selected after observing outcomes and crosses separately timed blocks. It cannot justify adding a fixed delay to calls. A separate prospective test should isolate confidence, preserve the existing correction veto and include genuinely new speech.

All 32 recognition streams completed. The largest recorded scheduling slip was 30.7 ms. Estimated Deepgram cost was $1.44. No OpenAI or ElevenLabs work ran during these blocks.
