# Which decisions are holding up an answer?

**Keep the current pause and draft checks.** Two retrospective screens tested whether an earlier authorization or slightly different spelling could reliably improve caller timing. Neither supplied enough evidence to risk a stale reply. The numbers below come from earlier development calls. No new reply crossed the deadline in either experiment.

## After selection

[Post-selection delays](endpoint/postselection.csv) · [Manual paths](endpoint/cases.csv) · [Opportunities](endpoint/summary.csv) · [Downside](endpoint/downside.csv) · [Paired sockets](endpoint/probe_summary.csv) · [Method archive](endpoint/methods.zip)

On 548 offers we could time 540 selections followed by permission. **374** of these gaps were already below 1 ms. Among 49 ambiguous utterances the median was 309 ms. Moving all later work earlier by that entire wait would still have moved none of the 16 eligible useful late replies into range. A correct interruption check can be worth more than an earlier authorization.

On 188 manual paths, the median from the request to end the turn until its final trigger was 155 ms. Of 111 paths with comparable guards and clocks, 87 replies were useful but late. Holding the real voice preparation, intervening updates, quiet requirement and remaining delivery time fixed left four possible crossings. Substituting an observed faster turnaround from another trial with the same waveform, worker, turn and exact final wording left three. One involved Flash. Requiring the same manual wait left one. Requiring the same final-word guard and interim wording left none.

The comparison also works in reverse. Four of 15 slower or alternate observations would have cost a previously timely answer, affecting three distinct targets. The samples for gains and losses differ. There is no valid net effect by subtraction. In a separate test with 185 matched socket pairs, the quicker connection setup predicted the quicker final just 96 times. The interval contains local scheduling, network and provider work. The logs cannot separate them.

## Before selection

[Coverage](eligibility/ceiling.csv) · [Held readings](eligibility/causes.csv) · [Matched changes](eligibility/changes.csv) · [Policies](eligibility/summary.csv) · [Overlap](eligibility/overlap.csv) · [Method archive](eligibility/methods.zip)

On [181 eligible development turns](../pacing/README.md), 45 had already supplied a matching reading at least 75 ms before the estimated writer start. Twenty-three first encountered a reserved or exhausted quota, ten the statement rule, eight the pacing interval, three primary confidence and one missing punctuation. Earlier admission and joining experiments already advanced 24 of those 45 in at least one configuration.

Redirecting only a local question's opening capitalization advanced one writer when restricted to unsplit turns. An exploratory extension that preserved the earlier segment advanced five and delayed one in the unloaded simulation. Every gain already occurred with the existing joined-preview option. A separate one-shot timer rechecked an unchanged question once the existing pacing interval had passed. It helped two selection-only starts on a single repeated question. It delayed another matching draft by 241 ms at an assumed 550 ms lane duration and one by 220 ms at 800 ms. Neither approach helped the 31 public clips. A faster estimated text start would still need an audible, correct and complete answer on a new recording.

## Can a second local reading restore the whole request?

On the [matched pauses](../../preview/transfer/README.md), keep the short reset and try one additional private transcript when the second question refers back to the first clause. Never replace the ordinary words. A previous nonquestion and a new direct question both needed at least three words and a plausible link. The [candidate](joining/methods.zip) supplied 12 possible drafts on 48 dependent questions. Eight matched the entire request before the last sound, representing only three scripts. Four were premature. It supplied none on the 48 matched separate questions. A shared noun or a pronoun can refer to a different subject, so those zero proposals do not establish safety.

In the [earlier call records](joining/live-summary.csv), 510 of 548 synthetic offers had a matching selection and single unhinted final. Even checking every possible pair of local readings, only 15 could have reconstructed the exact final request. Applying the word and question checks left four, all on one repeated script, all after the primary had already supplied those words. The logs lack individual sample windows, so this is a generous bound. No extra draft was submitted. A [separate test](joining/later-summary.csv) let a newer primary revise the start of a question. Only four of 35 proposals matched reliably, three with the right source words. The [timings](joining/later-timing.csv) include one plausible gain, alongside many unconfirmed guesses. Keep both screens offline.

[Matched-pause results](joining/summary.csv) · [Methods, tests and source hashes](joining/methods.zip)

## Would another connection make the writer faster?

A different experiment checked for an unanswered Luna request already waiting at least 260 ms. When a newer ordinary answer matched a supported primary reading, it could use a second warm connection once per onset. Each text would be sent only once. On 548 synthetic offers, 78 of 2,703 ordinary writers met the rule. Their [median time to first text](routing/predictive.csv) was 368 ms where observable, against 311 ms for those left on the original route. A shared upstream delay could affect both sockets.

Of the 412 useful late replies, 152 had enough timing evidence for this diagnostic. Only 13 of these would have taken the proposed route. Even reducing those token waits by 150 ms put just two more replies in range in the most generous calculation and zero after preserving the measured order of permission, synthesis and a complete opening with a 20 ms margin. Applying the median difference observed in the earlier [paired transport test](../socket-load/README.md) gave zero. The unmeasurable 260 late replies remain unresolved. Keep a single connection.

[All scenarios](routing/summary.csv) · [Paired timing substitutions](routing/substitutions.csv) · [Timing limits](routing/frontier.csv) · [Methods, tests, all decisions and input hashes](routing/methods.zip)

Both archives use the original relative paths under the private work directory and depend on the existing development recordings and logs. The simulations reuse different versions of the workers and repeated scripts. Neither is a caller trial.

