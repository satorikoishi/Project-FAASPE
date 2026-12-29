# Data movement on an existing key-value store

## Mixed-depth policy experiment

After the fixed-side study below, we ran the [actual AST analyzer, Arbiter and Profiler through a Redis adapter](redis_mixed.py). This isolates a portable part of the controller. The adapter uses no J-KV cache, size trigger, custom storage binary, heartbeat, delay injection or J-KV replay metadata. Storage-side execution uses the loaded traversal script. The client implementation issues dependent GETs over the same persistent connection. Both return the terminal key.

A separate depth-one calibration used 10 discarded and 101 measured pairs. Median cost was 75.319 µs for a remote GET and 85.519 µs for Lua. We use the former as the per-read term in the repository's linear latency model and the latter as the storage term. The analyzer produced `1 depth *` on the executed client function. Lookup evaluates the Arbiter once at registration for every integer depth from 1 through 16, then indexes that table at invocation. Each decision on the ordinary Arbiter path was checked against the table. The [frozen rule](evidence/redis-3e59c5c01002/frozen.json) selected the same sites as the hand-written Depth2 rule. Calibration took 19.90 ms and registration plus table construction 7.38 ms. Both costs precede timing.

The uniform input draws depths from {1, 2, 4, 8, 16} with equal probability. The shallow input gives depth 1 probability 0.8 and each other depth probability 0.05. Each block shuffles the six policies and replays one input per distribution, with new seeds across five blocks. The timer starts before dispatch and ends after any Profiler update, with one outstanding call. We exclude generation of the start key, checking the terminal key and writing the log. The Profiler uses its original 1.5× plus 200 µs violation rule with 5 flags in a window of 10. It receives the plan's expected cost without cache metadata. It never explored on these traces. All 36,000 returns and the final 1,000 links were [verified](evidence/redis-3e59c5c01002/verified.json).

|Policy|Uniform total (ms)|Shallow total (ms)|Uniform savings vs Lua|Shallow savings vs Lua|
|---|---:|---:|---:|---:|
|Client GETs|313.74|115.45|−386.73%|−86.61%|
|Lua|63.74|60.35|0|0|
|Depth2|63.62|56.69|1.65%|7.05%|
|Lookup|62.80|55.08|1.87%|8.74%|
|Arbiter|88.01|80.48|−36.11%|−31.15%|
|Arbiter and Profiler|105.36|98.19|−59.41%|−63.42%|

[Totals](evidence/redis-3e59c5c01002/summary.csv) are medians of five 600-call sums. Savings are medians of paired ratios within each block. Lookup saved 38.44% and 43.70% against the Profiler path, but just 0.04% and 1.02% against Depth2. There was no difference in selected sites between Lookup and Depth2. We attribute no algorithmic advantage to that small timing difference. Lookup was faster than fixed Lua in five of five blocks for each distribution. The uniform gain is small and could be outweighed by deployment cost in short runs. This example tests specialization on a finite input domain with fixed load and a read-only ring. It gives no bound for continuous or unseen parameters, variable results, changing queue conditions or a full serverless deployment.

Run `.\.venv\Scripts\python -B revision\redis_cloud.py --run mixed` from the repository root. The [per-call file](evidence/redis-3e59c5c01002/raw.csv) records timings in microseconds. The [per-block file](evidence/redis-3e59c5c01002/arms.csv) includes the lower nearest-rank p95 (rank 570 of 600) and path counts. See also the [seven tests](evidence/redis-3e59c5c01002/tests.txt).

## Result for the manuscript

We repeated two access patterns on a separate client and an unmodified Redis 6.0.16 server on CloudLab. In each trial the client either issued dependent Redis commands or invoked an equivalent preloaded Lua script on the server. With just one lookup, script execution increased median latency by 13.2%. For four dependent lookups, the script reduced median latency by 64.1%. For copying an encoded 1 MiB object it reduced median latency by 95.1%. All five repetitions agreed on the faster path for each workload.

The change in preferred location occurs even without a placement algorithm, function runtime or client cache. An existing store can support these specific access patterns. The experiment illustrates why avoiding data transfer can account for large gains and why the adaptive policy requires a separate comparison against simpler policies on the same backend.

|Operation|Remote client p50 (µs)|Server Lua p50 (µs)|Paired latency reduction|Lua wins|
|---|---:|---:|---:|---:|
|Copy a Base64 value (1 MiB raw)|30,169.59|1,486.17|95.07%|5/5|
|Walk 1 link|89.91|102.89|−13.20%|0/5|
|Walk 4 links|383.24|139.48|64.13%|5/5|
|Walk 8 links|775.02|144.05|81.41%|5/5|
|Walk 16 links|1,558.90|140.32|91.00%|5/5|

Each latency is the median of the five per-arm medians. Percentage reduction is the median over repetitions of `100 × (1 − Lua p50 / remote p50)`. Thus the two displayed latency columns need not yield the displayed percentage. A negative value favors the client. For example, in the four-link case the five Lua medians ranged from 99.51 to 139.79 µs. The five rounds shared a process and a deployment. The win count describes repeatability within this setup.

## Protocol and validation

* Both hosts reported Linux 5.15.0-203-generic, two Xeon E5-2630 v3 sockets, eight cores per socket and two threads per core. Redis ran in standalone mode with snapshotting and append-only persistence disabled. The client used one persistent TCP connection with TCP_NODELAY and RESP2 framing. There was one outstanding command at a time, no pipelining and no injected delays. SSH handled deployment and control. Measured traffic used the private data network directly.
* **Copy.** Two deterministic pseudorandom source values (seeds 0 and 1) each contain 1,048,576 bytes before encoding and 1,398,104 bytes in Redis. We alternated sources, resetting the destination at the start of each arm. Both paths perform one GET and one SET and return the SET acknowledgement. The client path moves the encoded object across the network in both directions. The Lua path performs the copy within Redis. After each operation we checked the acknowledgement and read back the entire destination against the expected bytes. This verification traffic occurs outside the timer and can influence the state seen by the next request.
* **Dependent reads.** We stored a ring of 1,000 keys, each holding the next key name. Each path follows the actual returned key for every GET, including wraparound. The starting keys are drawn from the same sequence within a pair (seed 841 plus the zero-based round number). We checked every returned terminal key against the modular reference. After all rounds we also checked all 1,000 links and both original source values.
* **Timing.** A monotonic clock on the client spans command framing through receipt and decoding of the final reply. Script loading, setup, trace generation, checks and file output are excluded. The timer includes Python and protocol overhead and, on the server path, EVALSHA dispatch and Lua execution. Each round ran copy and then depths 1, 4, 8 and 16. Client execution came first in rounds 0, 2 and 4. Lua came first in rounds 1 and 3. Each copy arm had 10 warm-up and 100 measured requests. Each traversal arm had 100 warm-up and 1,000 measured requests.
* **Scope.** Lua runs atomically on Redis. Remote GET followed by SET offers weaker isolation with concurrent writers. We tested equality of observable results in a single-client run. Following dynamically retrieved keys assumes a standalone store. These findings say little about cluster routing, multitenant isolation, arbitrary functions, concurrent saturation or recovery. The difference includes runtime and protocol overhead as well as data transfer. This study gives no cross-system speedup for FaaSPE, no Pocket validation and no estimate of adaptive policy benefit.

## Reproduction and audit trail

Run either command from the repository root. The local venv orchestrates SSH. Tests, measurements and aggregation run on the CloudLab hosts listed in `faaspe/nodes.txt`, with the client first. Use the existing `~/t01-env` client environment with pytest and the private addresses configured in [setup.sh](setup.sh). Reserve the nodes separately from other timing studies.

```powershell
.\.venv\Scripts\python -B revision\redis_cloud.py --run smoke
.\.venv\Scripts\python -B revision\redis_cloud.py --run full
```

[The launcher](redis_cloud.py) creates separate per-run directories, downloads the distribution packages into the storage user's directory and extracts them without system installation. Package versions follow the configured repository, so compare package hashes on a rerun. The server binds only to the private storage address on port 54242. It uses a fresh temporary password and shuts down when the control session ends or times out. The [experiment](redis_study.py) aborts on any mismatch. The [protocol tests](test_redis.py) run before either mode. Smoke uses one round with two warm-ups and five measurements per arm.

The launcher collects `revision/runs/redis-<id>/{client,store}/output/`. The archived full run [redis-fd1c36e0f4e4](evidence/redis-fd1c36e0f4e4/) includes the following records.

* [Five passing tests](evidence/redis-fd1c36e0f4e4/tests.txt) and [verification record](evidence/redis-fd1c36e0f4e4/verified.json) covering 45,100 checked invocations, of which 41,000 were measured.
* [Per-request CSV](evidence/redis-fd1c36e0f4e4/raw.csv) with depth zero for copy, Lua flag 0 for remote commands and 1 for server execution, negative sequence numbers for warm-up, source or start index, and elapsed microseconds. The recorded digest is for LF line endings.
* [Fifty arms](evidence/redis-fd1c36e0f4e4/arms.csv) and [paired results](evidence/redis-fd1c36e0f4e4/summary.csv).
* [Redis version](evidence/redis-fd1c36e0f4e4/version.txt), [package digests](evidence/redis-fd1c36e0f4e4/packages.sha256) and [script digests](evidence/redis-fd1c36e0f4e4/source.sha256).
