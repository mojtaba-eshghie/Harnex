# Cost (Overhead Experiment of the Tool Paper)

Benchmark complete.

Machine: win32, Python 3.11.9, 16 logical CPUs.

## Enforcer check-and-execute latency (us per PreToolUse call)

| mode | n | mean | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| in-memory | 100001 | 13.3 | 11.5 | 23.8 | 38.9 | 1535.2 |
| file-backed (hook state dir) | 5002 | 7030.7 | 7189.2 | 11928.3 | 16290.5 | 23175.6 |

## Post-call hook latency (us per allowed call: Enforcer.post_call with the recorded result, or closing the call when none was recorded)

| mode | n | mean | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| in-memory, all | 93416 | 9.2 | 8.6 | 17.2 | 29.2 | 714.7 |
| in-memory, with a result | 75443 | 10.9 | 9.1 | 17.8 | 31.4 | 714.7 |
| file-backed (hook state dir) | 4675 | 8059.0 | 7456.8 | 12423.8 | 16698.9 | 48283.6 |

Outcome events executed in the in-memory workload: 16323.

## Hook adapter end-to-end (200 calls, bundle bench\domains\tau2_airline\v1, fresh `py -3.11` process each)

| what | n | mean | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| end-to-end wall (ms) | 200 | 109.1 | 105.8 | 121.0 | 150.5 | 467.1 |
| adapter internal latency_ms | 200 | 12.4 | 9.9 | 15.9 | 29.6 | 369.0 |
| PostToolUse end-to-end wall (ms) | 183 | 108.4 | 105.7 | 120.1 | 146.8 | 301.3 |
| PostToolUse adapter internal latency_ms | 183 | 12.3 | 10.0 | 16.3 | 24.1 | 195.1 |
| bare `py -3.11 -c pass` (ms) | 20 | 37.4 | 37.8 | 39.7 | 39.9 | 39.9 |
| `import harnex.hooks.claude_code` (ms) | 20 | 91.2 | 90.9 | 94.4 | 95.3 | 95.3 |

Decisions: {'allow': 183, 'deny': 17}

## Checker time vs size (all RQ1 pairs)

| what | n | mean | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| full check (ms) | 412 | 338.45 | 117.63 | 1322.24 | 2529.62 | 4226.72 |
| default check (ms) | 412 | 291.62 | 92.27 | 1300.52 | 2317.57 | 3259.90 |
| product size | 412 | 6674.63 | 1950 | 23008 | 62720 | 84736 |
| events of G' | 412 | 14.42 | 15.00 | 17.00 | 19.00 | 19.00 |

corr(log time, log product size) = 0.513

## Certificates (Section K)

Pairs: 412, with a certificate (O3 holds, full product check): 328, verified: 328; errors: none.

| what | n | mean | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| certificate size (#pairs) | 328 | 8295.790 | 3220 | 28096 | 62720 | 84736 |
| certificate size (bytes) | 328 | 347030.573 | 127838 | 1186638 | 2875230 | 3673082 |
| generation (full check) ms | 328 | 120.534 | 35.251 | 463.646 | 1061.813 | 1504.693 |
| verification ms | 328 | 135.090 | 40.259 | 535.804 | 1217.676 | 1540.530 |
| verify / generate time | 328 | 1.278 | 1.170 | 1.714 | 5.020 | 14.523 |

Chained checks (`check_chain(..., against_reference=True, certificate=True)`):

| chain | steps | all_conformant | against_reference | composed_cert_verified | composed_cert_pairs | composed_cert_bytes | seconds | error |
|---|---|---|---|---|---|---|---|---|
| release v1->v2->v3 | 2 | True | conformant;conformant | True | 68 | 2634 | 0.011 | - |
| coding_agent/real:gh017_to_gh020 | 1 | True | conformant_sampled | True | 23008 | 914642 | 3.582 | - |
| tau2_airline/real:tau1_to_tau2 | 1 | True | conformant_sampled | True | 636 | 24442 | 0.371 | - |
| tau2_retail/real:tau1_to_tau2 | 1 | True | conformant_sampled | True | 6392 | 257158 | 0.712 | - |

CLI `harnex check-chain --against-reference --certs` on release v1->v2->v3: exit 0, all_conformant=True

## Peak memory (tracemalloc)

```
{
 "checker_largest_pair": {
  "pair": "coding_agent/REFINE_SUBPROCESS_0",
  "product_size": 84736,
  "peak_mb": 102.07428741455078,
  "seconds": 39.759951499989256
 },
 "enforcer_replay_10k": {
  "peak_mb": 0.04137992858886719,
  "bundles": 10
 }
}
```
