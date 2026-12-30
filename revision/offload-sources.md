# Kayak and ASFP source audit and CloudLab preflight

Both projects have public author implementations. We fetched the revisions below directly from their upstream repositories on both CloudLab nodes. We verified source identifiers, inspected the controllers and ran GCC header and syntax checks. The current hosts lack prerequisites for the unmodified setup. **We have no native system throughput or latency results from these checks.** The J-KV experiments compare implementations of selected policies on a shared backend. Keep that qualification in the abstract, captions and response to reviewers.

## Which sources correspond to the papers?

|Source|Pinned revision inspected|What identifies it|
|---|---|---|
|[Kayak, NSDI 2021](https://www.usenix.org/system/files/nsdi21-you.pdf#page=9) · [author publications](https://jimmyyou.github.io/)|[SymbioticLab/Kayak, 1e09ed4](https://github.com/SymbioticLab/Kayak/tree/1e09ed4966f1ff7569e8969a10b6388deea23962)|§5 points to this Splinter fork. This is the repository head at inspection. The paper gives no commit identifier.|
|[ASFP, USENIX ATC 2020](https://www.usenix.org/system/files/atc20-bhardwaj.pdf#page=5) · [author project list](https://ankitbhrdwj.github.io/)|[utah-scs/splinter, 7382303](https://github.com/utah-scs/splinter/tree/7382303182863a3f2ca575a3c421fdf4361885de)|§3 points to the Splinter repository. This is its head at inspection.|
|ASFP release cited by [Kayak §6](https://www.usenix.org/system/files/nsdi21-you.pdf#page=10)|[utah-scs/splinter, ATC'20, 0e153ba](https://github.com/utah-scs/splinter/tree/0e153ba01e77d6b14b65149519aa9b9f4c2fddbb)|The [tag lookup](evidence/offload-preflight/compute-release.txt) resolves the reference. The scheduler file has the same digest as the newer commit. Defaults for server features differ.|

The [legacy FaaSPE benchmark](../faaspe/lib/bench_util.py#L92-L110) samples the compute side with probability 0.5 for Kayak and a pushback action with probability 0.2 for ASFP. It does not invoke the [separate Python loop](../faaspe/lib/kayak.py). These random choices support neither a native comparison nor a test of dynamic control. Remove those product labels from prior performance claims.

## Kayak

The [paper, §§4–6](https://www.usenix.org/system/files/nsdi21-you.pdf#page=8) seeks high throughput under a tail-latency objective. The inner rate loop R adapts faster than the outer loop X controlling how much work executes at storage. The paper reports 200 Hz for R and 20 Hz for X, with a reference p99 target of 200 µs and an SLO sweep. The code below is the [synthetic client](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/splinter/src/bin/client/pushback-kayak.rs). The repository also has a [YCSB-T client](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/splinter/src/bin/client/ycsb-t-kayak.rs#L648-L741).

|Item|Upstream evidence and interpretation|
|---|---|
|Configuration|The [example TOML](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/splinter/client.toml-example#L74-L87) sets `invoke_p=100`, `max_out=16`, `slo=240000` cycles, R factor 4,000 and X factor 40,000. At the code's nominal 2.4 GHz the example target is 100 µs. Treat this as an example configuration, separate from the paper's 200 µs.|
|Initial state and path|The [initializer and sender](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/splinter/src/bin/client/pushback-kayak.rs#L349-L433) use the configured initial percentage for X. Previous X starts at 50.5 and previous throughput at zero. A draw below the current percentage selects invocation. Other requests execute through individual KV operations. The sender checks both outstanding requests and client queue length.|
|Latency and update gates|The [controller](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/splinter/src/bin/client/pushback-kayak.rs#L637-L693) selects order-statistic index 98 from the last 100 samples at multiples of 10 once there are more than 100. Each loop requires a receive signal, a nonzero factor, sample count divisible by that factor and an elapsed interval exceeding 2.4 billion cycles divided by the factor. These gates can leave X unchanged throughout a short trial.|
|Window adjustment|With latency in cycles, [R](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/splinter/src/bin/client/pushback-kayak.rs#L662-L673) proposes adding `3e-6 × (target − observed tail)` to the outstanding window. If the result is at most two, use half the old window with a floor of two.|
|RPC share adjustment|[X](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/splinter/src/bin/client/pushback-kayak.rs#L691-L727) computes rate in completions per millisecond using the nominal clock, then uses `2 × Δrate / ΔX` with X in percentage points. The step magnitude is at least one and becomes five when the magnitude of the gradient exceeds 20. A proposed move outside [0, 100] reverses direction.|

**J-KV adaptation.** [Kayak-Loop](offload_control.py) uses monotonic time and completion-driven checks spaced by at least 5 and 50 ms. It estimates p99 from up to 100 recent completions, converts the nominal gain to 0.0072 per microsecond, handles zero change in X and bounds the window by an externally specified concurrency cap. The [study](offload_study.py) uses a 5 ms target for the new transport and separately exercises the paper's 200 µs target. Report achieved throughput alongside the measured p99, target attainment, cap, actual outstanding counts and number of controller updates. A trial that misses the SLO cannot demonstrate throughput at that SLO. A simple fixed fraction cannot test convergence.

## ASFP

The [paper, §§3.1–3.2 and Algorithm 1](https://www.usenix.org/system/files/atc20-bhardwaj.pdf#page=7) attempts execution at storage first. On overload the server considers unfinished work left from the previous pass. The function restarts on the client with the received read/write set. Optimistic validation is part of the published transaction protocol.

|Question|Published policy|Public Splinter scheduler|
|---|---|---|
|What indicates overload?|Invocation work dominates dispatch. At least 16 old tasks and 16 new tasks are present, with maximum batch B = 32 and k = 2.|In [sched.rs](https://github.com/utah-scs/splinter/blob/0e153ba01e77d6b14b65149519aa9b9f4c2fddbb/db/src/sched.rs#L233-L266), the dispatcher must admit at least one new task. The old queue length must reach four (32/8) or the interval since the previous dispatch must exceed the time trigger.|
|What warrants keeping a task?|Keep it when `c < nD − (D + I)`. Here c is computation so far, n the number of accessed values, D the CPU cost of processing a request and I additional invocation overhead.|Only yielded tasks with `task.time() − task.db_time() > credit` can be stopped. [Credit is 0.5 µs](https://github.com/utah-scs/splinter/blob/0e153ba01e77d6b14b65149519aa9b9f4c2fddbb/db/src/sched.rs#L33-L37) converted to cycles. The [time trigger](https://github.com/utah-scs/splinter/blob/0e153ba01e77d6b14b65149519aa9b9f4c2fddbb/db/src/sched.rs#L171-L178) is 2,000 times that integer credit, approximately 1 ms. The comments disagree with this expression.|
|How is saved CPU credited?|The benefit grows with the number of separate requests avoided.|The [context](https://github.com/utah-scs/splinter/blob/7382303182863a3f2ca575a3c421fdf4361885de/db/src/context.rs#L265-L306) records elapsed database cycles plus fixed credits. The [GET, PUT and MULTIGET constants](https://github.com/utah-scs/splinter/blob/0e153ba01e77d6b14b65149519aa9b9f4c2fddbb/sandstorm/src/common.rs#L48-L52) are all zero in both inspected versions. This source does not implement the paper's per-access benefit formula literally.|

The [release manifest](https://github.com/utah-scs/splinter/blob/0e153ba01e77d6b14b65149519aa9b9f4c2fddbb/db/Cargo.toml#L48-L55) enables `pushback` and `ml-model` by default. The [newer manifest](https://github.com/utah-scs/splinter/blob/7382303182863a3f2ca575a3c421fdf4361885de/db/Cargo.toml#L48-L55) enables neither. Check both the compile-time feature and client `use_invoke` setting in any native experiment.

**J-KV adaptation.** [ASFP-Ready](../jkv/src/communication/offload.hpp) follows the paper's B/k threshold and cost inequality. It compares previous service CPU time with the current poll's CPU time and yields after one dependent GET and its compute step. The [client](offload_study.py) estimates D from server CPU measurements on GETs and I from the nonnegative difference between no-op invocation and GET medians. A pushed request restarts with an ordered, versioned prefix and retrieves the remaining values remotely. This is a read-only ring after initialization. The benchmark can check the returned terminal key and arithmetic result. It cannot validate general read/write transactions, the Splinter data plane or tenant isolation. Caps below 32 cannot satisfy the two queue thresholds at once. Report the number of actual pushbacks even when zero.

## Native prerequisites and observed results

The [Kayak setup guide](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/README.md) describes CloudLab xl170 hosts with Ubuntu 18.04, Linux 4.15.0-147, GCC 7.5.0 and Mellanox OFED. Its [installer](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/setup.sh#L14-L29) selects Rust nightly-2021-03-24. [Splinter's instructions](https://github.com/utah-scs/splinter/blob/7382303182863a3f2ca575a3c421fdf4361885de/README.md) refer to a separate two-machine CloudLab profile and a setup process that configures the application for the NIC. Its [newer setup script](https://github.com/utah-scs/splinter/blob/7382303182863a3f2ca575a3c421fdf4361885de/setup.sh#L12-L26) uses an unpinned nightly. The ATC release lacks that top-level script. All three revisions default to [DPDK 17.08](https://github.com/SymbioticLab/Kayak/blob/1e09ed4966f1ff7569e8969a10b6388deea23962/net/3rdparty/get-dpdk.sh#L7-L20). Their [native library build](https://github.com/utah-scs/splinter/blob/7382303182863a3f2ca575a3c421fdf4361885de/net/native/Makefile#L1-L30) also links libpcap, NUMA and libibverbs.

|CloudLab host role|Kayak and Splinter heads|Splinter ATC'20 release|
|---|---|---|
|Compute|[Environment and two GCC probes](evidence/offload-preflight/compute.txt)|[Tag resolution and GCC probe](evidence/offload-preflight/compute-release.txt)|
|Storage|[Environment and two GCC probes](evidence/offload-preflight/storage.txt)|[Tag resolution and GCC probe](evidence/offload-preflight/storage-release.txt)|

Both nodes reported Ubuntu 22.04.2, Linux 5.15.0-203 and GCC 11.4.0. The SSH environment exposed no `rustc`, `cargo`, `rustup` or `ofed_info` on PATH. The listed Ethernet devices were Intel and Broadcom, the `ens1f1` name expected by both newer setup scripts was absent, and the reserved huge page count was zero. GCC could not resolve the DPDK, verbs, pcap or NUMA probe headers in the default search path. In **all six clean checkouts**, checking the first DPDK-dependent C file, `net/native/ethpacket.c`, stopped at missing `rte_config.h`.

This failure is expected before DPDK generates its configuration. It establishes missing prerequisites on these nodes. It does not establish that a correctly provisioned native build would fail. No upstream installation script, Rust build, privileged command, driver change, interface rebinding or huge page allocation was attempted. A native comparison would need a separate compatible deployment, an archived toolchain and dependency set, verified compiled features and a matched workload. Keep the measurements in a separate system-level comparison if obtained.

### Reproduce the preflight

Run from the repository root in PowerShell. The [shell script](offload-preflight.sh) runs exclusively on the CloudLab hosts in `faaspe/nodes.txt`. It expects an existing `~/projects` directory, Git access to GitHub and a C compiler. It creates an independent private directory per call and retains its checkouts for inspection. The commands print fresh evidence without replacing the archived logs. There is no Python dependency.

```powershell
$nodes = Get-Content faaspe/nodes.txt
foreach ($entry in $nodes) {
    $target = $entry.Split(' ')[1]
    Get-Content -Raw -Encoding ascii revision/offload-preflight.sh | ssh -o BatchMode=yes -o ConnectTimeout=15 $target "tr -d '\r' | bash -s"
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect the two repository heads" }
    Get-Content -Raw -Encoding ascii revision/offload-preflight.sh | ssh -o BatchMode=yes -o ConnectTimeout=15 $target "tr -d '\r' | bash -s -- --asfp-release"
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect the ATC release" }
}
```

A zero exit code indicates that the inspection completed. Read the individual compiler diagnostics to determine whether a prerequisite was present. The evidence includes commit identifiers, selected file digests and host-level prerequisites. It contains no performance measurements.
