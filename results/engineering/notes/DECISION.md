# Decision before the second half

Recorded after the first 36 questions and before running the second half. **No local answer rule qualifies for live use.** Keep the normal cloud control. Evaluate the unchanged methods on the second half for replication only. Do not select another rule on that half or use either half to construct a live answer. [Predeclared screen](PROTOCOL.md) · [Full results](development/summary.csv) · [Judgments](development/judgments.csv)

Both sizes of the reader returned 23 candidate spans. Each got 12 fully correct and 11 wrong or incomplete. The quantized reader took a median 10.2 ms over all 36 questions including declines. The full-precision reader took 13.0 ms. The generative local quote method returned 14 candidates and passed 11. The grammar check and agreement variants did not return six candidates. Restricting spans left zero quantized candidates and one incorrect full-precision candidate. The cloud control passed 36/36. The resulting development screen fails both the minimum coverage and zero-error requirements for a live alternative.

Three independent AI readers evaluated 72 distinct question and answer pairs, with 17 duplicated judgments from nine questions. There were no disagreements on the three required criteria. These were **written** answers. No caller timing or pronunciation claim follows.

* Frozen development plan SHA-256 `541df14eb03021a9049e2ee51cd5f882f134ebbf213a97bdcc5f902ed0980317`
* Development summary SHA-256 `1fe764ca0545a4973bceacfe4f27c93f29ff2b69911572119b3b37aebf69df68`
* Judgments SHA-256 `da8a4c67c3350aebc67ec76bf8a1a17170450c5b3db85c75bfb08d022ba550fd`
