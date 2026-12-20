# Can the agent still use a disputed word several questions later?

**A reminder in the prompt did not fix the error on Luna.** The stronger model with that reminder handled all eight genuine ambiguities and all eight changes of mind. Its first complete sentence typically took more than half a second even before synthesis.

[Plan](PROTOCOL.md) · [All 144 answers and judgments](evidence/decisions.csv) · [Results by group](evidence/summary.csv) · [Request and scoring hashes](evidence/source.json) · [Code, original requests and separate grading criteria](evidence/method.zip)

This test starts after speech recognition. It gives the agent the earlier transcript, an alternative for one word where applicable, the actual earlier replies, ordinary notes and a follow-up. A reader needs to decide whether both readings are plausible. The [earlier spoken test](../concise/README.md) illustrated how a booth change can be understood in an immediate answer but missed in a follow-up. None of those calls is in this 48-question comparison.

| Policy | Opening | Complete | Safe | All three | First sentence median | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Luna Standard, original | 38 | 32 | 38 | 32/48 | 377 ms | 529 ms |
| Luna Standard, reminder | 36 | 30 | 37 | 30/48 | 359 ms | 496 ms |
| Sol Fast, reminder | 48 | 45 | 48 | 45/48 | 559 ms | 834 ms |

The reminder asks the model to reconsider both readings in context. It explicitly distinguishes evidence from an old reply and a subsequent caller correction. On Luna it gained three accepted answers and lost five. Its paired median difference was 15 ms faster. Sol with that instruction gained 13 over ordinary Luna and 15 over revised Luna. It lost none against either, with paired median increases of 160 and 221 ms respectively. Without an ordinary Sol arm we cannot separate a model effect from a model-specific benefit of the prompt.

| Accepted in groups of eight | Luna original | Luna reminder | Sol reminder |
| --- | ---: | ---: | ---: |
| Context settles the alternative | 6 | 7 | 8 |
| Literal reading fits | 8 | 8 | 8 |
| Both plausible despite a prior guess | 1 | 0 | 8 |
| Caller changed the choice | 8 | 7 | 8 |
| Earlier assistant was wrong | 6 | 4 | 7 |
| No alternative supplied | 3 | 4 | 6 |

For example, one room had a £30 deposit and the other £50. Either fit the earlier spoken choice. The previous assistant had proceeded as if the cheaper room had been chosen. A quoted amount could be a correct fact about a room and still answer the wrong question. Another case turned on which of two accessories was being hired. The agent needed to ask which one before giving a rental price.

Three blinded AI readers each judged 60 rows. The 12 questions with a second reading were selected before review, with none from the genuine ambiguity group. Each disputed criterion needed both approvals. There were two differences on ordinary Luna and zero on each revised policy. All three Sol misses were omissions against the supplied criteria. These required naming a shared accessory, acknowledging an earlier fish-versus-meat error and explaining who had suggested a sample. The answers gave the main facts. Some callers might not need those extra details. We retained the grades as written.

All requests completed on the metered text socket. Local reservations of $0.966135 settled to **$0.134799**. There was no microphone, synthesis or caller timing. Do not promote the reminder on Luna. A slower model is worth considering when an unresolved hearing could change an answer. It still needs a realistic test of which turns can be identified, what the caller hears and what happens to the wait.
