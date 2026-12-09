# QuotaLab

QuotaLab replays one timestamped request trace through two per-client API rate limiters. Compare admissions and modeled HTTP 429 responses, inspect a time interval, and export the underlying decisions as JSON.

## Run the demo

From this folder, use Python 3.11 or newer. The project uses the standard library and runs on localhost.

```console
python -m quotalab serve
python -m quotalab compare --scenario boundary --limit 6 --window-ms 10000 --burst-capacity 6
python -m unittest discover -s tests -v
```

Open [the QuotaLab dashboard](http://127.0.0.1:8161/). Start with **Burst and refill** and select **Policies disagree** to see the effect of fractional refill while the first burst is still inside the sliding window. Switch to **Window boundary** to inspect exact expiry and same-timestamp arrivals. In **Noisy neighbor**, select **mobile-client** and check whether the upload traffic consumes any of its budget.

## Replay your own test fixture

Choose a CSV in the dashboard or pass one to the CLI with `python -m quotalab compare --csv trace.csv`. Use the exact header below and sort by elapsed milliseconds. Rows at the same time are replayed in file order.

```csv
arrival_ms,client
0,inventory-sync
0,mobile
440,inventory-sync
```

An input has 1–1,200 requests across up to 24 hours, uses test client labels, and fits in 64 KiB. The simulator does not issue the trace's requests or accept network targets. Its HTTP API serves the dashboard and returns synthetic results.

## What it measures

| Policy | Rule | State per active client |
|---|---|---|
| Token bucket | Start full. Refill continuously at the configured limit divided by the configured window. Spend one token for each admitted request. | Current credits and last observed timestamp |
| Exact sliding window | Admit at most the configured number of requests in the interval ending at the current request. Entries exactly one window old expire. | Deque of admitted arrival times, capped at the configured limit |

The bucket represents one token as `window_ms` integer credits, refills by `limit` credits per millisecond, and caps credits at the burst capacity. This avoids floating-point drift. Denials do not spend quota. The sliding log only stores admitted requests, so a denied burst cannot extend its own wait. Each client has independent state. Each replay starts from an empty log and full bucket.

A blocked decision reports the earliest wait with no intervening requests from that client. The modeled HTTP `Retry-After` delay rounds it **up** to whole seconds. The endpoint itself returns a regular JSON report when the replay succeeds. [HTTP 429](https://www.rfc-editor.org/rfc/rfc6585#section-4) · [Retry-After](https://www.rfc-editor.org/rfc/rfc9110.html#name-retry-after)

## Interview discussion

A token bucket trades an exact rolling ceiling for bounded per-client state and smoother refill. The exact sliding window provides that ceiling and retains up to one timestamp per admitted request in the window. Runtime is linear in trace length under either policy because each admitted timestamp enters and leaves the log at most once. The demo assumes a single ordered clock and fresh state per run. A production gateway would also need shared atomic updates, client authentication, an expiry strategy for inactive client state, and tests under concurrent requests.

[Engineering walkthrough](ENGINEERING.md) covers a reproducible comparison, the expected evidence, and the model boundary.
