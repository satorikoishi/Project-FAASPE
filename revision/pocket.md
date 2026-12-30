# Pocket DRAM on two CloudLab hosts

## What the new experiment establishes

We ran the [Pocket authors' implementation at 2cec4cc](https://github.com/stanford-mast/pocket/tree/2cec4ccffd0596cf742aa0d2414388b3c9b7731d) on CloudLab. A native client on one host contacted the Java metadata server and TCP DRAM server on the other. The servers ran their original code. The client required [two missing return statements](evidence/pocket-bec3dabfa787/client.patch) for GCC 11. We used a fixed memory allocation and a precreated job directory. Every operation traversed the actual Pocket client and servers. We injected no delays.

The earlier FaaSPE comparison used a simulation whose application-level parameters remain unavailable. These new measurements supersede that comparison for the two workloads studied here. The [Pocket paper, §6.2, p. 436](https://www.usenix.org/system/files/osdi18-klimovic.pdf#page=11) reports unloaded Lambda access times of 437 µs per PUT and 317 µs per GET for the 1 KB DRAM point in Fig. 5. Its 1 MB throughput plot in Fig. 6 uses 100 Lambdas. These figures supply context only. We had no basis to derive a serial copy time from that aggregate rate. The successful CloudLab deployment also weakens any blanket claim of AWS incompatibility.

## Measurements

Run [pocket-bec3dabfa787](evidence/pocket-bec3dabfa787/) contains 8,160 measured serial operations or application calls across six rounds. The table reports the median and range of the six per-round medians. Warm-up samples are excluded. All six rounds shared one deployment, one client process, persistent connections and a fixed workload order. These descriptive ranges reflect variation within this deployment.

|Operation|Measured calls per round|Median p50 (ms)|Range of p50s (ms)|
|---|---:|---:|---:|
|PUT 1 KiB|500|0.487|0.317–0.506|
|GET 1 KiB|500|0.381|0.228–0.391|
|PUT 1 MiB|50|17.665|16.741–17.725|
|GET 1 MiB|50|13.366|12.956–13.680|
|Copy Base64 object, 1 MiB raw|20|41.402|40.227–41.758|
|Graph traversal, mixed k|240|0.341|0.206–0.393|

The mixed graph median conceals a large dependence on the number of reads. At k=1, 734 calls yielded a median round p50 of 0.192 ms and median round p95 of 0.353 ms. At k=2, 706 calls yielded 2.110 ms and 14.983 ms respectively. The distribution of roots and fanout matters. Similarity between the new 41.402 ms copy measurement and the historical integer label of 40 ms cannot validate that simulation. The graph measurement does not recover the historical 80 ms label either. See the [original audit](audit.md), [serial CSV](evidence/pocket-bec3dabfa787/raw.csv), [per-round statistics](evidence/pocket-bec3dabfa787/arms.csv), [summary](evidence/pocket-bec3dabfa787/summary.csv) and [independent check](evidence/pocket-bec3dabfa787/audit.json).

### Inputs, timers and checks

* The [client](pocket/study.py) uses a [small C interface](pocket/bridge.cc) to the [original PocketDispatcher](https://github.com/stanford-mast/pocket/blob/2cec4ccffd0596cf742aa0d2414388b3c9b7731d/client/pocket/pocket_dispatcher.cc). It calls MakeDir, PutBuffer and GetBuffer directly. This avoids a historical Boost.Python ABI dependency. The native code still handles file creation, lookup, block metadata, data transfer and stream completion. As in the [upstream buffer benchmark](https://github.com/stanford-mast/pocket/blob/2cec4ccffd0596cf742aa0d2414388b3c9b7731d/microbenchmark/latency.py), the client knows the requested buffer length. The native client can retain block locations between calls.
* The Python client uses a local monotonic clock. For single operations the interval starts just before entering the native API via ctypes and ends on return. Each size uses a sequence of fresh PUTs followed by GETs of those keys, with 50 warm-ups per operation at 1 KiB and five at 1 MiB. Pseudorandom input generation, external buffer allocation and byte comparisons are outside those intervals. We check every return code and compare each read against the original value.
* Copy times one GET and one dependent PUT, including the intermediate status check. The 1,048,576 source bytes become 1,398,104 bytes after Base64 encoding before timing. We prewrite one source per round. Pocket creates a fresh destination per copy, whereas the J-KV replay updates a versioned destination. Each copy is read back and compared outside its timer. This extra traffic can affect subsequent measurements.
* Graph traversal fetches a root, decodes its adjacency for k=2 and serially fetches each indicated neighbor. The timer includes buffer allocation, request construction and traversal. We prepopulate 3,663 projected adjacency lists from the repository's Facebook edge file using the [checked replay's projection](run.py). An empty list uses one space because the client expects a positive read length. List byte lengths are available locally and the reference data are used for verification after timing. Each ordered response sequence must match. Neither graph nor copy discards warm-up calls.
* The [independent checker](pocket_verify.py) matched the six sequences of root and k pairs and the six copy source digests to [checked-main](evidence/checked-daa1c3e82f15/arms.jsonl). It also checks visit counts and byte totals for the graph. Logical input matching leaves differences in caching, RPCs, encoding, versioning, execution paths and timer boundaries. Report the Pocket measurements in a separate panel. They do not identify the causal effect of FaaSPE's controller or a cross-system speedup.

### Concurrency verification

We launched [independent client processes](pocket/concurrent_clients.py) on the compute host. Each made 64 PUTs to disjoint keys and 64 GETs, rotating the reader to the next client's keys whenever the width exceeded one. Each client wrote one 1 MiB value and 63 values of 1 KiB. A barrier preceded each operation. Every read matched its deterministic original byte for byte. The measured peak counts overlapping native API calls on the client clock, using half-open intervals. They verify concurrent operation and data visibility. The barriers and separate write and read phases preclude steady-state throughput claims.

|Clients|PUTs|Verified GETs|Peak PUTs|Peak GETs|
|---:|---:|---:|---:|---:|
|1|64|64|1|1|
|4|256|256|4|4|
|16|1,024|1,024|16|16|
|32|2,048|2,048|32|32|

The [API event log](evidence/pocket-bec3dabfa787/events.csv) contains all 6,784 intervals. The [width summary](evidence/pocket-bec3dabfa787/concurrent.csv) records the measured peaks. The [verification record](evidence/pocket-bec3dabfa787/verified.json) includes LF-normalized raw file hashes, graph trace hashes and source object hashes.

## Reproduction

From the repository root, select the smoke check or the full experiment. The third command independently checks the archived full run. An optional argument such as `revision/runs/pocket-<id>/client/output` selects another full run for checking.

```powershell
.\.venv\Scripts\python -B revision\pocket_cloud.py --run smoke
.\.venv\Scripts\python -B revision\pocket_cloud.py --run full
.\.venv\Scripts\python -B revision\pocket_verify.py
```

[The launcher](pocket_cloud.py) uses SSH and `faaspe/nodes.txt` in the existing client, storage order. CloudLab performs all compilation, testing, timing and aggregation. Use isolated hosts with the existing private interfaces, Ubuntu amd64 tools, Git, CMake, GCC, Boost headers, curl, Python and the client's `~/t01-env` with NumPy. The storage node needs at least 2 GiB free in `/dev/shm`. No root privileges or system-wide package installation are required. A clean run fetches pinned Git sources and the [build script](pocket/build.sh) checks jar hashes. OpenJDK versions follow the distribution's APT repository. The full run used GCC 11.4, OpenJDK 8u514, NaRPC 1.3, Commons CLI 1.3.1 and SLF4J 1.7.12 with its simple logger.

The [supervisor](pocket/store.py) binds both servers to the private storage address only, using ports 55210 and 55211. Use this unauthenticated prototype on a trusted experimental network only. It registers 32,768 blocks of 64 KiB each on tmpfs in eight regions. After the control session closes or times out it stops its two children and removes its temporary RAM directory. The [configuration](evidence/pocket-bec3dabfa787/config.txt), [selected server log lines](evidence/pocket-bec3dabfa787/connections.txt), [shutdown record](evidence/pocket-bec3dabfa787/shutdown.txt), [package hashes](evidence/pocket-bec3dabfa787/packages.sha256) and [harness hashes](evidence/pocket-bec3dabfa787/harness.sha256) describe the run. Full logs stay under `revision/runs/pocket-<id>/{client,store}/output`. The checker emits `revision/runs/pocket-audit-<id>/audit.json`.

**Compatibility and limits.** The original optimized client crashed during directory creation. After fixing the missing return in CrailStore::AddBlock, the trial reached the first read and crashed. Adding a return to CrailInputstream::Close resolved that failure. Both functions were declared to return an integer. Their callers discard the value. We kept the source checkout intact and changed only a separate build copy. These startup failures contributed no measurements. The deployment uses the original metadata and DRAM paths with a manually created namespace. It omits the Kubernetes controller, elastic allocation, tier selection, Lambda invocation and multi-node scale-out described in the [authors' deployment instructions](https://github.com/stanford-mast/pocket/blob/2cec4ccffd0596cf742aa0d2414388b3c9b7731d/deploy/README.md).
