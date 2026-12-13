# M7 reliability comparison: with and without the wrappers

Seed `20261212`, 100 requests per arm, offline (0 model calls). Both arms meet exactly the same injected faults: whether attempt *k* of request *i* fails is SHA-256(seed, dependency, i, k). The services behind the faults are the real seeded mock tables. Time is simulated (one request every 5.0 s; retry waits advance the same clock).

Wrapper limits (`configs/reliability.yaml`): {'max_attempts': 3, 'waits_s': [0.25, 0.5], 'breaker_failure_threshold': 3, 'breaker_open_seconds': 30}.

Profiles: `transient`: each attempt fails with p=0.3; `outage`: each attempt fails with p=0.05, every attempt fails for requests [[30, 60]].

| Profile | Dependency | Wrappers | Succeeded | Success rate | Calls to service | Retries | Refused by open breaker | Fallback records | Simulated wait (s) |
|---|---|---|---|---|---|---|---|---|---|
| transient | erp | without | 66/100 | 66% | 100 | 0 | 0 | 0 | 0 |
| transient | erp | with | 99/100 | 99% | 147 | 47 | 0 | 1 | 15.0 |
| transient | sensor_feed | without | 71/100 | 71% | 100 | 0 | 0 | 0 | 0 |
| transient | sensor_feed | with | 96/100 | 96% | 141 | 41 | 0 | 4 | 13.25 |
| outage | erp | without | 64/100 | 64% | 100 | 0 | 0 | 0 | 0 |
| outage | erp | with | 70/100 | 70% | 94 | 18 | 24 | 30 | 6.0 |
| outage | sensor_feed | without | 66/100 | 66% | 100 | 0 | 0 | 0 | 0 |
| outage | sensor_feed | with | 70/100 | 70% | 93 | 17 | 24 | 30 | 6.0 |

Reading: *without* wrappers a failed attempt is a failed request. *With* wrappers a transient failure is retried (at most 3 attempts) and a request that still fails gets an explicit fallback record instead of a silent error; during an outage the circuit breaker opens after 3 failed requests and further requests are refused at once (no call to the failing service) until the 30 s cool-down, so the outage is not hammered. An open breaker does not make a request succeed: inside the outage window every request fails in both arms; the gain in the outage profile comes from retries outside the window, and the breaker reduces the load on the failing service.
