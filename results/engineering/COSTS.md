# Spending on the current engineering trials

[Estimates by provider and activity](api-costs.csv) · [Meter](../../control/budget.py) · [Token settlement](../../workers/tiers.py) · [Local report](../../bench/spend.py)

The approved limits are **$50 for Deepgram, $50 for ElevenLabs and $70 for OpenAI**. The limit applies to each provider separately. All three include outstanding reservations. An experiment never gets a new allowance when it restarts. A private draft can consume money even if the caller hears nothing.

The cloud runner on this Mac uses `.local/rush/caps.sqlite`. It obtains a write transaction before reading the accumulated amount and saving a new reservation. A request reaching a provider's limit is rejected. The existing database also has per-provider guards on new entries so a process running older code cannot use a higher limit. The [tests](../../tests/test_budget.py) exercise boundary behavior using temporary ledgers. The historical study using `.local/spending.sqlite` has its own limits and has no access to these balances. The historical dollar figures in the [earlier report](../cloud/README.md#what-the-runs-cost) describe that earlier work.

The amount columns are in US dollars and integer millionths of a dollar. One entry can cover an entire stream minute or a single text request. It need not correspond to a completed turn. The current regional voice route reserves two cents per started Deepgram stream minute and separately rounds the [return-track audit](../../bench/cloud_review.py) to whole minutes. The [speech client](../../workers/voice_output.py) allows $0.18 per thousand text units plus two units per submission. The [text client](../../workers/tiers.py) checks the profile, serialized input size and output cap. It reduces the reservation only for a matching completed response with valid usage. Failed work, cancellations and unverified usage stay in the estimate.

The report covers this project from 19 December 2026 at 05:07:15 UTC through the exclusive UTC time printed in the file. Recreate the current view without loading any API credentials.

```sh
.venv/bin/python -m bench.spend results/engineering/api-costs.csv --since 2026-12-19T05:07:15+00:00
```

These controls apply to the local project. Activity outside this ledger, account-specific prices, taxes and provider credits can change the actual bill. Neither a ledger entry nor a successful request proves the amount charged by the provider. No individual API keys or private receipt details are included in the report.
