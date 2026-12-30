# Cloudburst on CloudLab

## Two-host deployment

The [two-host verification](evidence/cloudburst-pair-481778312857/verified.json) completed **8,000 checked traversals**. Cloudburst's caller, scheduler, single executor and optional Anna cache ran on the compute node. The Anna monitor, router and one memory server ran on a separate storage node. This is a small deployment with fixed roles. Cloudburst's scheduler retains local mode, and no cluster manager is present.

| Executor path | Checked at each of widths 1, 4, 16 and 32 | Per-call evidence | Private TCP connections observed on each host |
|---|---:|---|---|
| Direct to Anna over TCP | 1,000 | [Calls](evidence/cloudburst-pair-481778312857/client/tcp/calls.csv) · [Digests](evidence/cloudburst-pair-481778312857/client/tcp/runs.csv) | [Compute](evidence/cloudburst-pair-481778312857/client/tcp/connections.txt) · [Storage](evidence/cloudburst-pair-481778312857/store/tcp/connections.txt) |
| IPC to local Anna cache with remote Anna storage | 1,000 | [Calls](evidence/cloudburst-pair-481778312857/client/ipc/calls.csv) · [Digests](evidence/cloudburst-pair-481778312857/client/ipc/runs.csv) | [Compute](evidence/cloudburst-pair-481778312857/client/ipc/connections.txt) · [Storage](evidence/cloudburst-pair-481778312857/store/ipc/connections.txt) |

Both hosts observed the router and memory service endpoints on the private storage interface at ports 6450 and 6200. The compute node received executor replies at port 6461 for direct access and cache replies at port 6800 for IPC. Sessions demonstrate connectivity between the two hosts. They cannot establish how many individual reads crossed the network. The Python function entry points remained on loopback. The two paths exercised fresh independent services. After each path the supervisors verified process exit and absence of listeners in the reserved port ranges. See [TCP compute](evidence/cloudburst-pair-481778312857/client/tcp/stopped.txt), [TCP storage](evidence/cloudburst-pair-481778312857/store/tcp/stopped.txt), [IPC compute](evidence/cloudburst-pair-481778312857/client/ipc/stopped.txt) and [IPC storage](evidence/cloudburst-pair-481778312857/store/ipc/stopped.txt).

**Proposed response to R1 and R2.** We deployed the upstream Cloudburst scheduler and executor on one CloudLab host and Anna's routing and in-memory storage services on another. We verified direct TCP access and a separate configuration with the upstream Anna cache at the executor. Each path replayed the same 1,000-input dependent-read trace using four future batch widths. All 8,000 invocations returned the expected sequence identifier and traversal checksum. The input and result digests match the corresponding J-KV replay. The two implementations have different invocation and result delivery protocols. We use this experiment to establish functional compatibility and use controlled same-backend comparisons to attribute performance changes to placement.

## Single-host verification

The [CloudLab verification](evidence/cloudburst-6ed43098bff7/verified.json) completed **8,000 checked traversals** on 30 December 2026 UTC. All eight replays of the same 1,000-input trace matched the J-KV reference digests. Each returned request sequence and checksum also matched the independently expected value. Setup and the separate square-function check are excluded from these counts.

| Executor path | Width 1 | Width 4 | Width 16 | Width 32 | Evidence |
|---|---:|---:|---:|---:|---|
| Anna TCP | 1,000 | 1,000 | 1,000 | 1,000 | [Calls](evidence/cloudburst-6ed43098bff7/tcp/calls.csv) · [Digests](evidence/cloudburst-6ed43098bff7/tcp/runs.csv) · [Client log](evidence/cloudburst-6ed43098bff7/tcp/client.log) |
| Anna IPC cache | 1,000 | 1,000 | 1,000 | 1,000 | [Calls](evidence/cloudburst-6ed43098bff7/ipc/calls.csv) · [Digests](evidence/cloudburst-6ed43098bff7/ipc/runs.csv) · [Client log](evidence/cloudburst-6ed43098bff7/ipc/client.log) |

Both topologies replay a single trace. Repeating that trace validates result delivery at different batch widths and across different deployments. The 16,000 calls do not constitute 16,000 independent inputs.

## Scope of the evidence

This is a functional check of the authors' [Cloudburst runtime](https://github.com/hydro-project/cloudburst/tree/07905ae3f489fb2a9b920f701c3023c02ee8b877), [Anna KVS](https://github.com/hydro-project/anna/tree/53956c9c7bc5a5e966872d36a45fc8f002480678) and [Anna cache](https://github.com/hydro-project/anna-cache/tree/573fc1eeef1b1a0fd1a4aef45ed11ef79c9820a0). The [local-mode instructions](https://github.com/hydro-project/cloudburst/blob/07905ae3f489fb2a9b920f701c3023c02ee8b877/docs/local-mode.md) require a running Anna instance. The [executor](https://github.com/hydro-project/cloudburst/blob/07905ae3f489fb2a9b920f701c3023c02ee8b877/cloudburst/server/executor/server.py#L91-L100) selects the client according to the management address. This distinction matters when interpreting a comparison with a caching system.

| Path | Processes in the replay | How the client is selected |
|---|---|---|
| TCP | Anna monitor, router, memory server, Cloudburst scheduler, executor and caller | Upstream local configuration with a null management address. The executor uses `AnnaTcpClient`. |
| IPC | The same roles with an additional default Anna cache | The executor's management address is set to loopback to select `AnnaIpcClient`. Its IPC requests go to the cache. The scheduler and caller retain their local configuration. |

Each topology runs the two paths sequentially with fresh processes. There is one executor and one storage shard. The IPC case exercises a real cache process with a local scheduler. No management service, cluster placement, elasticity, distributed replication or causal cache is exercised. A function returns the executor's actual Anna client class and the value it read. This establishes which client handled the request. A cache hit rate cannot be inferred from the class name.

## Reproduction

From the repository root in PowerShell, use the project virtual environment for SSH orchestration. To reproduce the **two-host check from scratch**, use the following command.

```powershell
.\.venv\Scripts\python.exe -B revision\cloudburst_split.py --run verify
```

The [two-host launcher](cloudburst_split.py) uses both entries of `faaspe/nodes.txt`. The [build recipe](cloudburst_split_setup.sh) requires the same dependencies and CPUs on both nodes. In addition to the compatibility changes below, it configures the Anna request, reply and routing addresses on the private interfaces at `10.10.1.1` and `10.10.1.2`. These endpoints are intended for an isolated experiment network with trusted peers. The [supervisor](cloudburst_remote.py) checks the local listener addresses and captures established connections on both hosts. Only the synthetic workload, runtime code, run configuration and reference manifest are needed. The results go to `revision/runs/cloudburst-pair-<id>/verify-<batch>/{client,store}/output/`. The archived run used the equivalent two steps below. For a new build replace the example ID in the second command with the one just printed by the first. The archived batch was `verify-700609da`.

```powershell
.\.venv\Scripts\python.exe -B revision\cloudburst_split.py --run build
.\.venv\Scripts\python.exe -B revision\cloudburst_split.py --run verify --prepared cloudburst-pair-481778312857
```

For the **single-host check**, the second entry from `faaspe/nodes.txt` supplies the CloudLab host. The short check and the full check each use a new private directory. Run them separately from the split deployment because the services use the same ports.

```powershell
.\.venv\Scripts\python.exe -B revision\cloudburst_cloud.py --run smoke
.\.venv\Scripts\python.exe -B revision\cloudburst_cloud.py --run verify
```

- [Launcher](cloudburst_cloud.py) sends the scripts and the [J-KV reference manifest](evidence/checked-950b0cbb326b/arms.jsonl), then retrieves `revision/runs/cloudburst-<id>/output/`. All downloads of upstream software, compilation, execution, comparison and aggregation happen on CloudLab.
- [Setup](cloudburst_setup.sh) expects the node with private address `10.10.1.2`, logical CPUs 26–31, the Ubuntu 22.04 development environment, Git, CMake, g++, Protobuf, ZeroMQ, spdlog, fmt, Python 3.10 with venv and network access to the public repositories. The checkout builds at lower scheduling priority. It extracts YAML packages into its own directory, installs Python dependencies in a private venv and uses no privileged operations.
- The upstream CMake projects download old dependencies. The recipe switches to Ubuntu libraries, includes the spdlog file sink header, links fmt and supplies a file mode for an unused disk serializer. The Python packages differ from the historical requirements to work on Python 3.10. The runtime binds TCP to loopback and uses private IPC paths in place of `/requests`. The archive includes [source revisions](evidence/cloudburst-6ed43098bff7/upstream.txt), [toolchain](evidence/cloudburst-6ed43098bff7/environment.txt), [Python packages](evidence/cloudburst-6ed43098bff7/python.txt) and [script hashes](evidence/cloudburst-6ed43098bff7/source.sha256). Each new run additionally saves checkout diffs and YAML files under its output directory. These changes leave the upstream scheduling, cache handling and execution logic intact.
- [Verification](cloudburst_node.py) starts only its own processes and stops them on exit. It checks for conflicting listeners before launch. If a process exits, the client times out or a result differs, the run fails. Only a completed run produces `verified.json`. Build logs remain under `~/projects/cloudburst-<id>/` on the node.

## What the checks establish

The caller registers and executes a square function, creates a 128-key ring and checks every link through the executor. Each traversal uses the previous GET result as the next key. The function returns a unique request sequence and a CRC32 of the ordered, zero-delimited values. The caller independently generates the expected bytes from the ring offsets. It checks every sequence and checksum, then reads all 128 links back through the caller's Anna client. These are read-only traversal checks. They do not test cache coherence under writes.

Each group submits up to 1, 4, 16 or 32 [futures](https://github.com/hydro-project/cloudburst/blob/07905ae3f489fb2a9b920f701c3023c02ee8b877/cloudburst/shared/future.py) before retrieving any results. The last group can be shorter. This checks request association with multiple outstanding futures. The number of simultaneously executing functions is unmeasured. The same process and data are reused across widths. The short run uses a 32-call prefix per width. The full run uses the 1,000-call chain trace for seed 77002, with depths 1, 2, 4, 6, 8 and 16. It requires equality with the J-KV manifest for the input trace, logical initialization specification and CRC sequence. The initialization digest describes the intended ring and the set of keys touched during setup. It cannot establish identical physical cache residency.

For R1, report this check separately from same-backend placement ablations. For R2, the two-host deployment demonstrates separate execution and storage processes in a real external system. For R3, these traversals supply no historical File-replicator or K-hop latency evidence. Use the original figures and archived logs to explain those labels. No cross-system speedup, throughput or tail-latency estimate follows from this check.
