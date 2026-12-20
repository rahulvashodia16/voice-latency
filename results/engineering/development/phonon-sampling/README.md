# Does turning off sampling prevent voice errors?

**No rating changed.** With the original punctuation, 19 of the 24 texts passed at the default temperature and the same 19 passed at zero. Across the full test, the voice repeated the word Willow twice in the same position, once at each setting. Keep the default.

[Design](PROTOCOL.md) · [Individual takes](evidence/offers.csv) · [Groups](evidence/summary.csv) · [Matched comparisons](evidence/paired.csv) · [Frozen method](evidence/method.zip) · [Hashes](evidence/hashes.json)

## Listening test

One blinded AI listener heard all 72 scored renditions, including two forms of 12 choice questions and one form of 12 statements at each temperature. Two setup streams were excluded. A separate setting replaced the dash before the alternatives with a comma. No paired change in temperature or punctuation changed a judgment. These are repeated texts, with one synthesis per setting. Both instances used the library defaults for the seed.

| Text | Temperature | Faithful | Median first audible block | p95 | Median stream complete |
| --- | ---: | ---: | ---: | ---: | ---: |
| Choice, dash | 0.3 | 11/12 | 14.2 ms | 19.8 ms | 65.6 ms |
| Choice, dash | 0 | 11/12 | 14.9 ms | 15.2 ms | 64.4 ms |
| Choice, comma | 0.3 | 11/12 | 14.5 ms | 17.1 ms | 71.1 ms |
| Choice, comma | 0 | 11/12 | 13.1 ms | 15.7 ms | 69.6 ms |
| Statement | 0.3 | 8/12 | 13.3 ms | 15.7 ms | 59.3 ms |
| Statement | 0 | 8/12 | 14.6 ms | 16.2 ms | 58.8 ms |

The 12 flagged clips include four pronunciations of Calais with a final s, two each of metres and millilitres with unexpected sounds, two repetitions of Willow, and two uncertain s-like noises at the beginning of Frances. The reader replayed all 12. Uncertainty counts against fidelity. These observations concern this voice and listener, and pronunciation judgments may vary. No omissions were heard. The two repeated words establish that a repetition can occur inside isolated synthesis. They do not locate the cause of each past fault in a call.

This ran offline on the Mac at 24 kHz. Time starts at synthesis with the voice already loaded. The 13–15 ms group medians exclude the caller’s microphone, network, recognition, answer generation, permission, SDK and playout. No paid API was used. Compare the [separate Flash screen](../flash-pauses/README.md) and the [recorded caller comparison](../../spoken-output/README.md).
