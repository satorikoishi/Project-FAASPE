# FaaSPE • Draft point-by-point response for the major revision

Working document for the authors. Section and page references point to the submitted PDF. Each entry separates the proposed reply from the manuscript edits still to make. The entries describe completed measurements and do not imply that the PDF has been revised. Replace the editorial notes and repository links with the final page, figure and table references before submitting a separate Summary of Changes.

## Opening statement

Thank you for identifying the need to separate the cost of the storage path from the value of the placement algorithm. We re-examined the historical plots, tested alternative policies on J-KV and repeated two operations independently on Redis. Even with a warm cache, the preferred execution side can change with the number of sequential accesses. A simple threshold often captures most of the benefit. When static analysis fails, short histories of observed accesses grouped by input can improve over the original feedback policy. On the graph we tested, an application-specific rule using the hop count alone was faster still. We also measured where runtime feedback increased requester time.

### How to read the new measurements

The original deployment description on p. 6 specifies a platform host, six storage hosts and a separate requester. Our controlled J-KV replays use two hosts. One hosts the requester, controller and local cache. The other runs a single in-memory J-KV shard. The replays use last-writer-wins updates, or LWW, and trusted inline operations. The two-host results establish within-deployment comparisons. They cannot recover missing measurements of the original cluster.

**Earlier J-KV replay.** The [fixed-trace experiment](evidence/t23-b26b938cbebe/study.json) covers 24 cases and 13 policies. Ordinary points use five repetitions with 100 warm-up and 1,000 measured invocations each. Low-frequency and copy checks have separate lengths. Each policy starts from the same snapshot and cache preparation for a case. We verify input order, operation counts, success indicators and final state. The graph and list checks validate access patterns. They cannot establish equivalence of complete application response bodies. Requester times in this harness include logging work and may overlap earlier checks or heartbeat sampling.

**New J-KV replay with output checks.** The [design](evidence/checked-daa1c3e82f15/design.json) uses six seeded repetitions per case with randomized policy order. Each arm starts with empty policy history, specified cache contents and no discarded invocations. Each repetition has 240 calls per arm, or 20 for copy. We [checked 77,640 requests across 384 arms](evidence/checked-daa1c3e82f15/derived/verified.json) for matching inputs, visits, ordered value checksums, final values and versions, and timer consistency. The checksums cover the values read in order. The graph kernel still stops after reading the specified adjacency lists. It does not construct or return a complete neighborhood. No delay was injected.

The [requester](checked.py) starts each timer after a ready signal and stops when it receives success and a checksum. This includes interprocess communication, decisions, execution, checksum work and feedback. Per-call verification, in-memory record construction and the heartbeat sampled before every block of 50 requests fall outside that interval. The separate loop wall time includes these costs. Initialization, source analysis and calibration precede that loop. Final state verification and file output follow it. We report the median across repetitions of each paired reduction, calculated as `100 × (1 − candidate / baseline)`. For this J-KV replay the reduction compares sums of requester times unless stated otherwise. The [analysis](checked_report.py) also records p95, wall time, win counts and descriptive bootstrap intervals resampling six paired runs. These runs share one deployment.

**Independent Redis experiments.** The [fixed-side control](redis-study.md) compares client commands and preloaded Lua within a single Redis installation. We report reductions in client p50 for this control. The separate mixed-depth adapter includes the placement policy and reports cumulative requester time. Neither experiment uses a J-KV cache or placement oracle. No times are pooled or divided across the two systems.

**Placement reference.** For an input at trace position *i*, let Cᵢ and Sᵢ denote forced compute and forced storage executor times. The earlier replay uses medians across repeats at that position. The new replay uses one observation per side at that position within the same seed because inputs can change across seeds. We charge the reference time of the final side and divide the sum of these charges by Σᵢ min(Cᵢ, Sᵢ) to obtain normalized placement loss (NPL). A tie counts as correct. This offline reference measures selection cost. It cannot observe both alternatives under exactly the same instantaneous queue. Single observations are particularly susceptible to timing noise. Actual requester times remain the primary performance outcome.

Author action for §V. Replace the ambiguous single setup with a table separating historical comparisons, controlled serial replay, injected load, actual background traffic and CPU quota trials. Include all timing boundaries, sample counts, seeds, cache preparation, the processing of ties and failed or incomplete trials. The [verification summary](evidence/t23-b26b938cbebe/derived/verified.json), [measurement notes](validity.md) and [configuration](paper.json) support this table. Identify the legacy rule-based reference separately. The dynamic scripts used predefined placement rules and a different charging procedure, so the historical and new Table V values are not interchangeable.

## Reviewer 1

### R1.1 • Contribution and necessity of J-KV

The placement question can be studied on an existing store if its operator exposes the required hooks. We built J-KV to instrument both execution paths under one interface and to control the point at which a cached read can redirect execution. A compatible implementation needs versioned reads and writes, shard-local invocation of a vetted operation, and a way to report cache and load observations. Cache-path redirection additionally requires an explicit indication that restarting the operation is safe. An implementation with only an ordinary storage API can still supply a remote-access baseline.

We tested whether an existing store can execute these operations on the data side. On unmodified Redis 6.0.16, a Lua script followed returned keys and a second script copied an encoded object. [All 45,100 invocations passed the result checks](evidence/redis-fd1c36e0f4e4/verified.json), including warm-up. We used 41,000 for the reported timings. These operations establish a concrete alternative for studying data movement. Porting the cache redirect, version management and load feedback remains separate work.

Author action for §§I, III-B, IV and VI, pp. 1, 3–4, 6 and 11. Present J-KV as the experimental substrate. Remove the claim of priority in Table VII and the conclusion unless a feature-by-feature comparison substantiates it. Separate implemented operations from the conceptual API in Table II. The [protocol](../jkv/proto/jkv.proto), [cache](../jkv/src/cache/cache.cpp) and [controlled operations](../jkv/src/store/revision_replay.hpp) are the relevant implementation boundaries.

We went one step further and [ran the source analyzer, Arbiter and Profiler over unmodified Redis](redis-study.md) for a bounded dependent traversal. The timed path includes dispatch and feedback. An alternative precomputed the same Arbiter decisions at registration for depths 1 to 16. All 36,000 calls returned the expected terminal key. Over five blocks, the lookup reduced cumulative time relative to always executing Lua by 1.87% for a uniform depth mix and 8.74% for a shallow-heavy mix. The ordinary Profiler path cost 59.41% and 63.42% more than always executing Lua. There were no exploration samples. Even steady-state Python decision and feedback work can cost more than the transfer it avoids. The lookup matched a hand-written depth-two cutoff on every input. This adapter shows which parts of our approach can run over an existing store. The J-KV-specific first-read hook and load observations remain outside this test.

### R1.2 • Different compute and storage execution costs

The common computation term cancels in Eq. (4) only when both sides incur the same cost. Let Kc and Ks denote the computation costs of the same kernel on the respective executors. A compute choice is justified when

    Φcache(AD, ŝ) + Kc ≤ Tfunc + Qload + Ks.

The quantities Kc and Ks must exclude work already charged in the path model. We tested this extension with identical CPU work and different cgroup quotas on the two executors. The original model selected the slower side in both directions in the [preliminary trials](evidence/t4-875d523a0d23/derived/cpu.csv). The [larger quota experiment](evidence/t4-f0948f1a6bd0/derived/cpu_summary.csv) also exposed two failures of a fixed correction. The estimated difference could be misleading on equal resources, and a later size redirect could reverse a correct initial decision.

A separate [three-repeat follow-up](evidence/t4-51fb53747c5f/derived/cpu_summary.csv) used 8 warm-up and 32 measured calls per point. With 25% CPU on the storage executor, depth 1 and 256 KiB objects, the original, fixed-difference and combined policies had median executor latencies of 22.37, 15.04 and 7.87 ms, respectively. Their final placement error rates were 100%, 100% and 0% under a 5% tolerance. The combined policy accounted for computation at the redirect point and suppressed the differential on identical resource profiles. At depth 5 with 1 KiB objects and the compute executor limited to 25%, the fixed and combined variants both made zero errors under this criterion, yet their latencies were 5.67 and 5.93 ms. The correction has a deployment cost and can slow down a request.

Author action for §§III-C3–4 and V, pp. 4–6 and 9–10. Report the initial and final choices separately, label the extension optional, show calibration separately from evaluation and give the calibration cost. For instance, [24 training calls in the heavy storage-limited bucket](evidence/t4-51fb53747c5f/calibration-slow-storage.csv) cost 376.82 ms in aggregate. State that quotas emulate unequal CPU capacity with real work. Different architectures, runtime implementations and arbitrary user functions remain untested.

### R1.3 • What a prediction violation can establish

A violation detects a high residual on the chosen side. Both sides may slow down while preserving their order. Conversely, the chosen side may match its prediction exactly while the other side is faster. We therefore distinguish the post-execution violation V in Eq. (6) from the event E that the final side costs more than the other side under the paired reference.

|Measured workload|P(E given V), precision|P(V given E), recall|P(E given no V)|
|---|---:|---:|---:|
|Dynamic Input|5.62%|5.45%|35.47%|
|Dynamic Load with delay injection|4.33%|5.88%|19.53%|

These are [medians of per-run diagnostics](evidence/t23-b26b938cbebe/derived/diagnosis_summary.csv) using strict errors, the original policy and all measured calls with valid predictions. Coverage was 100% in these two cases. They do not measure the precision of the event that started an exploration. On Dynamic Input, warm-up had already installed an override. All 1,000 measured initial decisions in each repetition used it, leaving no normal window updates. We cannot infer trigger precision from those calls. Under a 5% tolerance the all-call precision and recall on this input were 4.87% and 4.78%.

The [paired ablation](evidence/t23-b26b938cbebe/derived/benefit.csv) disabled only exploration initiated by the violation window. It retained the heartbeat, safe redirect and unknown-analysis path. The original policy took an additional 147.61 ms per 1,000 calls on Dynamic Input and 127.86 ms on injected Dynamic Load, using median paired executor-time differences. Both regressions occurred in all five repetitions.

The [new J-KV diagnostics](evidence/checked-daa1c3e82f15/derived/violations_summary.csv) expose considerable variation across inputs. For original FaaSPE, strict all-call precision and recall were 62.14% and 24.29% on mixed hot and cold keys, 1.83% and 4.48% on varying sizes, and 100% and 11.26% on alternating cache states. All three had full prediction coverage. On the alternating trace only a median of six of 240 calls updated the violation window. On the graph trace prediction coverage was 28.96% and no run had a defined precision. Reporting zero precision in this last case would conflate missing evidence with false alarms. The violation signal alone gives no reliable estimate of the savings from probing the other side.

Author action for §III-D, Table III and §V-C, pp. 5, 9–10. Replace any equivalence between residuals and wrong placement with a testable hypothesis. In a separately named [experimental policy](refined.py), group history by observable input, require a prospective gain before probing, and expire an override when its use limit is reached or the observed load changes enough. Report the decision and update cost, inconclusive probes and periods without valid predictions. Preserve the original as a control.

On the [longer replays](evidence/checked-950b0cbb326b/derived/violations_summary.csv) we evaluated errors above a 5% tolerance against one forced pair per trace position and seed. With mixed depths and initial cache states, median precision reached 74.07% but recall was only 8.10%. With alternating cache states, median precision reached 100% but recall was 3.20%. These are residuals calculated after execution, including cases where a compute miss uses a storage estimate as a proxy. High precision among infrequent flags can coexist with many missed opportunities. We cannot justify treating a residual as a reliable indicator of which side is faster.

### R1.4 • Isolating the value of adaptive placement

We held the J-KV implementation fixed and changed the access path or policy one factor at a time. On Dynamic Input, [executor p50](evidence/t23-b26b938cbebe/derived/metrics_summary.csv) was 7.238 ms for remote reads and writes, 1.633 ms for compute execution with the hot cache and 1.083 ms for forced storage. Size alone achieved 1.188 ms, the calibrated depth rule 1.023 ms, depth plus size 1.019 ms and original FaaSPE 1.208 ms. The remote and cached compute paths select the same side, so placement NPL cannot measure their access-path difference.

In a separate [five-repeat experiment](evidence/t23-2cc1a0faa003/derived/comparisons_summary.csv), each policy started with empty feedback history and ran 300 calls. The modified policy with cost reuse reduced cumulative requester time relative to original FaaSPE by 7.97% on Dynamic Input, 6.61% on injected Dynamic Load and 7.19% on K-hop Stable. It lost to depth plus size by 0.72%, 5.04% and 6.02%, respectively. These figures are medians of within-repeat ratios. Improving the original design does not establish an advantage over the simpler alternative.

We therefore evaluated a different decision point. The new [CacheCost rule](checked.py) places a depth-dependent size threshold on the first safe GET. A miss redirects the operation to storage. On a hit, the cache compares the actual bytes with the threshold before returning the object. The rule uses no violation history. We calibrated on separate repeated-read measurements, then [froze the table](evidence/checked-daa1c3e82f15/frozen.json) before evaluation. Training took 7.55 seconds on this deployment. The fixed depth cutoff was 3. The cost table used 65,537 bytes at depth 1, 1,025 bytes at depth 2 and zero for the calibrated depths of 3 or more. An unknown depth falls back to the configured 128 KiB threshold. This is an alternative algorithm. Its results must be attributed to the new rule.

|Case and candidate|Against original FaaSPE|Against Depth+Size|Against Hit+Depth+Size|Against forced storage|
|---|---:|---:|---:|---:|
|Alternating hot and cold, CacheCost|5.88%|−4.24%|0.14%|−6.73%|
|Mixed hot and cold, CacheCost|11.85%|0.52%|−0.01%|0.70%|
|Varying sizes, CacheCost|19.97%|0.51%|1.39%|−1.47%|
|Linked traversal, CacheCost|8.40%|−1.29%|1.01%|8.24%|
|Encoded copy, CacheCost|3.62%|2.10%|−0.27%|−0.46%|
|Graph, CacheCost|−14.35%|−0.21%|−0.15%|−104.78%|
|Graph, CacheFanout|59.17%|63.09%|63.11%|24.02%|

These [paired reductions in cumulative requester time](evidence/checked-daa1c3e82f15/derived/savings_summary.csv) include regressions as negative entries. The generic cost table often improves on original FaaSPE, yet rarely shows a convincing advantage over the simple rules. The graph case is a failure of that table. The separate graph-specific rule in R2 main 3 used information available from a cached adjacency list. The differences also depend on the objective. On the [linked traversal](evidence/checked-daa1c3e82f15/derived/metrics_summary.csv), original FaaSPE achieved a better NPL than CacheCost (1.010 versus 1.030) while taking longer in aggregate.

Author action for the abstract, §I, §§V-A–C and §VII. Remove unsupported peak speedups and separate the effects of remote access, caching, execution side and controller cost. Show the frozen threshold per batch, with the [earlier calibration](evidence/t23-b26b938cbebe/frozen.json) choosing depth 8 and the [300-call calibration](evidence/t23-2cc1a0faa003/frozen.json) choosing depth 9. Avoid pooling those batches with the new replay. Discuss the different calibration objective and timed work before interpreting threshold changes. Include the [paired intervals](evidence/checked-daa1c3e82f15/derived/savings.pdf) and compare against the best simple control for each workload.

**Further controls.** We compared the same feedback policy with its original and locally refitted timing models. We also tested an alternative, LearnedAD. It uses the registered expression where possible. For unsupported loops it estimates the access count from up to nine past calls with the same scalar argument. The policy sends a deep invocation to storage immediately. A shallow or unclassified invocation can redirect at its first safe read based on a miss or a depth-specific size cutoff. It has no explicit two-sided exploration. All fitted quantities come from [separate hot-read calibration](evidence/checked-2a65c4f86662/frozen.json) except the online history. The calibration took 7.53 s once per deployment in this experiment. It must be amortized across invocations.

In [five fresh blocks](evidence/checked-2a65c4f86662/derived/savings_summary.csv), LearnedAD reduced cumulative requester time relative to original FaaSPE by 10.12% for linked traversals and 10.18% for varied sizes. Relative to the refitted FaaSPE these reductions were 10.38% and 6.92%. Relative to calibrated depth plus size they fell to 0.75% and 3.17%. On alternating cache states it lost 0.38% to depth plus size. On these statically supported workloads the online history is inactive. These differences therefore concern dispatch and controller cost. The graph comparison below separately tests the contribution of learning.

The [run without checksums](evidence/checked-054a39f45453/derived/savings_summary.csv) addresses a potential asymmetry in verification. Python constructs a byte string before applying CRC, whereas C++ uses existing memory. Without either CRC, LearnedAD still improved over the original by 9.94% on links and 25.08% on varied sizes. The fitted depth cutoff changed from three to four across batches. These experiments do not estimate the marginal cost of CRC by subtraction.

## Reviewer 2

### R2 main 1 • Deployment assumptions

By disaggregation we mean that the invocations execute in a compute service and obtain persistent state from a separate storage service. This alone creates a data-transfer cost. The option to execute an operation on the owning shard is an additional capability that requires support from the storage operator. The prototype assumes that the operator can deploy and authorize equivalent operations on both sides. An ordinary remote data interface alone does not grant that capability.

Author action for §§I–II, pp. 1–2. Cite the primary sources assembled in the [platform evidence](platform-evidence.md). Distinguish remote state access, restricted database-side procedures and programmable service execution. For example, Lambda with EFS and an Azure Functions input binding illustrate remote state access. A Cosmos DB JavaScript stored procedure illustrates bounded execution within one logical partition. The standalone Redis experiment assumes that all the accessed keys are reachable by one script. Do not infer hardware placement, arbitrary code migration or deployment of FaaSPE inside a commercial provider.

### R2 main 2 • Why study this in serverless systems?

Other distributed applications face the same transfer trade-off. The serverless setting gives the controller a function definition at registration and arguments at invocation, while an executor may see few calls before losing its history. This motivates a pre-execution estimate and creates a specific economic question. How many subsequent calls can repay the cost of exploration?

We isolated short histories by keeping data warm and resetting feedback for each of ten identities per repetition. They execute the same logic. With 1, 5, 20 and 100 calls, cumulative executor times per identity were 0.905, 4.560, 18.900 and 102.484 ms for original FaaSPE, compared with 0.866, 4.415, 18.172 and 90.969 ms for depth plus size. These [summaries](evidence/t23-b26b938cbebe/derived/low_frequency_summary.csv) first take the median across identities in a repetition and then across five repetitions. The experiment addresses history length. Cold container startup and the lifetime distribution of deployed functions remain separate questions.

Author action for §§I, III-C2, V-B2 and VI. Replace claims of exclusivity and guaranteed benefit for rare functions. The manuscript describes a selected trace with six calls per minute while motivating a much lower rate. Give the selection criteria, time granularity, eviction model and original trace identifier if retaining Fig. 7. A low-frequency sensitivity sweep alone cannot substantiate a day-long production replay.

In a complementary [prefix analysis](evidence/checked-2a65c4f86662/derived/prefix_summary.csv) we retained the first 1, 5, 20 and 100 calls of each graph replay. The median sums of requester times were 2.02, 8.85, 41.60 and 224.16 ms for original FaaSPE, compared with 1.27, 7.43, 25.40 and 104.19 ms for LearnedAD and 1.26, 5.97, 18.79 and 94.37 ms for K-Only. These nested prefixes are correlated. They exclude setup and use warm data. A function that bears the entire cost of calibration would not recover it in these short histories.

### R2 main 3 • Scope beyond ordinary cache hits

A cache decides where to obtain a particular value. Placement also decides where to execute the remaining accesses. Under the same hot-cache preparation and 1 KiB values, a single read took 0.431 ms on compute and 1.012 ms on storage. Six serial reads took 1.291 and 1.032 ms, respectively, in the [forced-side controls](evidence/t23-b26b938cbebe/derived/metrics_summary.csv). Thus a hit can accompany either preferred execution side. These repeated reads measure sequential request overhead. The separate linked traversal tests data-dependent addressing.

The consequences of feedback also depend on the cache state. In [240-call experiments](evidence/t23-1e34fbe07020/derived/metrics_summary.csv) with three reads of each distinct key, changing the fraction of keys initially hot changed the relative performance of the original and no-violation policies. With all first reads cold, their NPLs were 1.044 and 1.562. With all first reads hot, they were 1.381 and 1.003. The hot fraction refers to the first read of each key. Later reads of that key can hit.

To test this directly, we added online controls that use the same [first GET in the cache](../jkv/src/cache/cache.cpp). Hit redirects only on a miss. Hit+Size also redirects large objects. Hit+Depth+Size also redirects when the estimated depth reaches the calibrated cutoff. The tests include the cost of checking and redirecting, with no extra cache query. On six alternating 40-call segments with three reads per distinct 1 KiB key, [CacheCost took 8.27% more requester time than Hit](evidence/checked-daa1c3e82f15/derived/savings_summary.csv). On hot variable-size inputs it saved 48.09% against Hit but only 1.39% against Hit+Depth+Size. A cache-only policy can be competitive when cache state is the main source of variation.

The graph test offers a different case. Starting vertices were drawn uniformly from the projected graph and K was drawn from {1, 2}. Every required key was initially hot. When the analyzer cannot resolve the loop bound and K=2, CacheFanout counts neighbors in the cached first adjacency list and compares one plus that count with the calibrated depth cutoff. The scan and any redirect are timed. It uses the specific space-delimited representation and a known two-hop access pattern. The [median reduction against forced storage](evidence/checked-daa1c3e82f15/derived/savings_summary.csv) was 24.02%, with all six runs favoring CacheFanout and a descriptive 95% bootstrap interval of 20.67–27.35%. Against the earlier feedback enhancement, Reuse, the reduction was 26.77%. These are results for a specialized rule on one graph projection. This comparison alone cannot separate the value of inspecting the adjacency list from the value of knowing K.

We therefore added K-Only, which chooses compute at K=1 and storage at K=2 before issuing a read. In [five additional 1,000-call blocks](evidence/checked-950b0cbb326b/derived/savings_summary.csv), CacheFanout reduced requester time by 60.92% against original FaaSPE but lost 4.00% against K-Only, winning just one block. This does not establish an advantage for parsing the adjacency list.

On the [fresh 400-call graph inputs](evidence/checked-2a65c4f86662/derived/savings_summary.csv), LearnedAD reduced requester time by 63.97% relative to Early, the same rule without input history. It saved 59.98% against FaaSPE and 26.01% against Reuse, but took 8.18% longer than K-Only. The descriptive 95% paired interval for savings against K-Only was −13.53% to 3.20%. Automatic estimation can approximate an input rule on this access pattern. We have no evidence of superiority over a good hand-written rule.

Author action for §§III and V. Specify what is visible before execution, what is only observable at a safe GET, and what can inform a later invocation. State the data encoding, restart constraints and overhead of observing cache state. Keep Table VII's feature descriptions tied to documented capabilities.

### R2 other 1 • Reproducibility of the motivation experiment

The submitted Fig. 1 combines measurements with a proxy for storage execution. A single remote access cannot establish the cost of a multi-access function. The proposed replacement uses forced compute and storage execution for the same access pattern, with cache state and object size held fixed within each comparison. The previous subsection gives one crossover observed directly. We distinguish same-key sequential reads from a linked traversal in which each read identifies the next key.

The [Redis results](evidence/redis-fd1c36e0f4e4/summary.csv) give an independent example with genuine dependencies. On a ring of 1,000 keys, each GET supplies the next key. With one link, Lua increased client p50 by 13.20%. At 4, 8 and 16 links it reduced p50 by 64.13%, 81.41% and 91.00%. All five rounds agreed on the winning path for each length. Each trial used one persistent TCP connection, one outstanding command and no pipelining. The client clock includes protocol handling, server work and decoding the final reply. Both paths returned the same terminal keys. The experiment captures runtime and protocol costs together with data movement. It cannot assign the entire difference to network transfer.

Author action for §II-B and Fig. 1, p. 2. Replace the proxy or label it explicitly. For each panel report the hosts and processes, connection topology, implementation, object bytes, logical operations, cache preparation and observed hits, concurrency, repetitions and timer. Show whether the nominal storage latency includes computation. Replace the historical configuration in Table IV where the plotted measurements come from the two-host system.

### R2 other 2 • Real contention versus artificial delay

The text on p. 2 describes both delay injection and background function traffic. We cannot reconstruct the original Fig. 1c procedure from that description. We tested the two mechanisms separately. The serial load trace adds 0 or 2 ms on the storage path. It uses 1 KiB inputs and a distinct depth schedule, so subtracting Dynamic Input from Dynamic Load would confound load and workload changes.

In the [real contention experiment](evidence/t4-8e148d2e5db6/derived/load_summary.csv), an independent process sent CPU-consuming FUNC operations at target rates of 25, 260 and 25 per second for one second each. At depth 8 and four outstanding requests, the original policy's foreground FUNC queue p50 was 0.013, 30.528 and 0.013 ms. Heartbeat round-trip p50 was 0.989, 51.434 and 0.911 ms. Foreground client p95 was 1.633, 111.075 and 1.449 ms. The queue timer starts immediately after the server receives the message and ends at dispatch. It excludes network and earlier transport buffering. The heartbeat is a round trip, so the two timers need not agree.

Author action for §§II-B–C, III-D2 and V-C1. Replace untraceable load multipliers with a [measured time series](evidence/t4-8e148d2e5db6/derived/figures/switching.pdf). In this experimental path GET, PUT, FUNC and PING share a bounded FIFO with a single service thread. Remove the separate-queue claim for these data. Explain the additional receiver thread and distinguish this path from the default inline service.

### R2 other 3 • Terminology

Proposed wording for the first use in §§II–III follows.

> We use a function's abstract syntax tree (AST) to construct a reverse Polish notation (RPN) expression. When the expression is supported, evaluating it with the invocation parameters gives an estimate of access depth (AD). The optional transaction path uses optimistic concurrency control (OCC) to validate recorded versions.

Author action. Use OCC consistently in Table II, §III-B, §V-C4 and Fig. 11. Define IPC, RPC, LWW and NPL at first use. Distinguish the number of serial API calls from the number of unique keys.

### R2 other 4 • Threat model, isolation and fault handling

The measured inline configuration assumes a trusted operator and vetted shard-local operations. It provides no tenant sandbox. The experimental redirect is permitted on an explicitly safe first GET before any write or external effect. This restriction prevents a redirect from replaying an already issued write in the supported harness. It provides no general protection against a malicious operation, a crash during a write or a lost reply. On errors the harness records failure or stops the replay. Successful replays cannot establish durability or exactly-once execution.

The new J-KV cache rules use an opt-in experimental build and a restricted replay key prefix. These checks scope the experiment and provide no authentication guarantee. The Redis control uses a single client, with persistence disabled. An atomic Lua copy and separate client GET and SET operations can diverge under concurrent writes. The result checks establish equivalence only for the tested schedule.

Author action for §§III-B, III-C4, IV, V-C4 and Tables II and VI. Distinguish the [optional process runners](../jkv/src/store/function_runner.cpp) from the measured L0 path. Remove unverified warm-container and primary-backup claims and any assertion of automatic failover. Describe the [local validation path](../jkv/src/store/occkvs.cpp) separately from the LWW experiments. The available [wire protocol](../jkv/proto/jkv.proto) exposes transaction begin and validation but lacks a standalone commit message. Correct the round-trip accounting in Fig. 11 or withdraw the comparison. The audit also lacks evidence of the claimed LRU eviction policy. Retaining claims about recovery or tenant isolation requires implementation-specific evidence, including failure and resource-exhaustion tests.

### R2 other 5 • Disaggregated baselines

The [remote control](policies.py) keeps the function on compute and sends real GET/PUT requests to a separate J-KV shard, bypassing the local cache and disabling remote function execution. The cached compute control changes the access path. Forced storage changes the execution site. Depth alone, size alone, their combination and the no-violation ablation test whether additional decision logic earns its cost. The remote control represents a disaggregated access pattern under common storage semantics. Its results cannot rank independent products.

In the new [J-KV copy experiment](evidence/checked-daa1c3e82f15/derived/metrics_summary.csv), median client p50 was 59.12 ms for uncached remote access, 41.44 ms for cached compute and 5.41 ms for forced storage. CacheCost sent every copy to storage and took 5.42 ms. This workload rewards avoiding transfer of a large intermediate object. A fixed placement achieved essentially the same latency. Independently, on [standalone Redis](redis-study.md), a server-side Lua copy reduced p50 by 95.07% relative to client GET and SET. Both Redis paths returned an acknowledgement and we read back every destination outside the timed interval. This is a within-Redis comparison with no adaptive controller. It supplies an external check of the mechanism and cannot establish a ranking of serverless platforms.

We also deployed the upstream [Cloudburst and Anna components](cloudburst.md) with the caller, scheduler, one executor and optional cache on one host and the in-memory storage service on another. We replayed one 1,000-input dependent-read trace over direct TCP and through the executor's local Anna cache. With groups of up to 1, 4, 16 and 32 futures, all 8,000 sequence identifiers and checksums matched the reference. Batch width describes caller submissions. It does not measure concurrent function execution. The scheduler used local mode without a cluster manager. This experiment establishes functional agreement for the tested trace.

The historical [policy entry point](../faaspe/lib/bench_util.py) used fixed-probability proxies for Kayak and ASFP. We have implemented two separate [policy controls](external-baselines.md) on J-KV. Kayak-Loop uses measured completion rates and tail latency to adjust admission and placement. ASFP-Ready applies the published overload and cost tests to unfinished work, returns a versioned read set and restarts the computation on the client. Both paths check the same dependent reads and arithmetic. Our [source audit](offload-sources.md) documents differences from the released implementations. We could not deploy the original DPDK stacks on these hosts. This comparison covers read-only invocations on J-KV and supplies no native Kayak or Splinter performance measurements.

In a [separate five-round study](evidence/offload-3eaa3d4b9f1f/summary.csv), we checked all 317,440 responses and recorded 1,841 pushbacks. Of these, 1,809 occurred in 5,120 CPU-intensive ASFP-Ready calls with an outstanding cap of 64. At that point fixed storage completed 3,953 requests/s with a p99 of 27.87 ms, compared with 2,990 requests/s and 59.17 ms for ASFP-Ready. Kayak-Loop reduced effective concurrency to a median peak of 25. It achieved a p99 of 13.35 ms and 1,092 requests/s, missing the 5 ms target. In separate tests with cap 32, neither workload met the 200 µs target in any round. FaaSPE with direct reads also trailed fixed storage at cap 64 on the CPU workload, at 2,175 requests/s and 67.14 ms. Each number is a median of five per-round measurements. These results show the costs of client restarts, admission control and placement in a small deployment. They do not establish general superiority for any policy.

Even at cap 16, where the two queue thresholds preclude pushback, ASFP-Ready and fixed storage differed in median throughput on the CPU workload (3,923 and 3,515 requests/s). We therefore interpret these five-round differences cautiously. Isolating the net benefit of pushback would require additional deployments and interleaved trials with the same entry point and the feature toggled.

Author action for §§V–VI. Withdraw the randomized proxies from system rankings. Identify the J-KV implementations in legends and report the observed concurrency, SLO attainment and pushback counts alongside throughput. Limit the Cloudburst statement to functional agreement. Retain the deployment manifests for all comparisons.

### R2 other 6 • Pocket, AWS and simulation fairness

The historical comparison used published Pocket-DRAM measurements as inputs. Klimovic et al., *Pocket*, OSDI 2018, p. 436, Fig. 5, reports unloaded 1 KB PUT and GET labels of 437 μs and 317 μs. Its Fig. 6 reports aggregate throughput from 100 concurrent Lambda functions for the 1 MB point. That throughput does not identify a single invocation's GET and PUT times. We have not recovered the original conversion, size mapping, injection site, whether real I/O was counted twice or the treatment of contention. We also lack a deployment log isolating a specific AWS incompatibility. We cannot defend the historical synthetic comparison as a measured external-system result.

We therefore ran a new [two-host Pocket experiment](pocket.md). One host used the native C++ client with two missing return statements repaired for the compiler. The other ran the original metadata and TCP DRAM services with a fixed 2 GiB allocation. No service delays were injected. The median of six per-round medians was 0.381 ms for a 1 KiB GET and 0.487 ms for a PUT. At 1 MiB the corresponding measurements were 13.366 and 17.665 ms. In a separate concurrency check, 3,392 GETs recovered the bytes written by 3,392 PUTs. Peak overlapping calls reached 1, 4, 16 and 32 for each operation. Barriers separate these operations. The measurements cover a fixed deployment without elasticity or Lambda.

Author action for §V and Figs. 5–6. Remove the historical simulation and the unsupported incompatibility explanation. Present the new measurements separately, with the workload, deployment and timing boundaries. Distinguish replaying a request sequence from simulating the service time of a storage system. See the [source audit](audit.md).

## Reviewer 3

### R3 major 1 • The apparent multi-second values in Fig. 6a

We traced the apparent values to adjacent labels at the same vertical coordinate. The PDF contains four distinct text placements. In Cloudburst, Pocket order, File-replicator displays 33 ms and 40 ms, and K-hop displays 78 ms and 80 ms. The plotting routine truncated the numbers to integers above the axis limit. The [source map](evidence/history/fig6a_sources.csv) and [layout check](evidence/history/fig6a_audit.pdf) establish the labels only. Neither recovers the original unrounded medians.

Figure 4 measures one GET. The archived 1 MiB entries for local-cache and remote access are 4.907 and 23.945 ms for FaaSPE and 5.165 and 17.770 ms for Cloudburst. The application includes different work. In the verified copy replay, 1,048,576 input bytes became 1,398,104 encoded bytes and the operation issued one GET and one PUT. For the audited graph workload, K=1 retrieved only the starting adjacency list. The second hop introduced additional reads when applicable. Adding medians of independent operations cannot reconstruct the median of an end-to-end function. We cannot provide a quantitative decomposition of the four historical values without the corresponding raw data.

R2 other 5 gives the new copy timings on two independent backends. The [new J-KV replay](checked.py) checks the sequence of values read, counts GET and PUT visits on each call and verifies the destination bytes and final version after each arm. Redis checks every copy by reading it back. Neither measurement reproduces the original Cloudburst or Pocket configuration. These new observations should be plotted in their own panels with explicit timer boundaries.

In the new Pocket deployment, a GET and dependent PUT of the 1,398,104-byte encoded object took 41.402 ms by the median of per-round medians. We wrote a new destination each time and verified its contents outside the timer. We [matched all six graph input sequences and copy source digests](evidence/pocket-bec3dabfa787/audit.json) to the controlled J-KV replay. For 734 one-hop queries, the medians across rounds of p50 and p95 were 0.192 and 0.353 ms. For 706 two-hop queries they were 2.110 and 14.983 ms. The extra reads depend on the starting vertex. The proximity of the new copy time to the historical 40 ms label does not validate that simulation. The new graph times likewise cannot explain the historical 80 ms label. The new Cloudburst verification used a different, read-only chain workload.

Author action for §§V-A–B and Figs. 4 and 6. Split label positions and show readable units at final column width. Plot the actual p99 separately or use a whisker length of p99 minus median. The old plot supplied the full p99 as a distance above the median. The audit also found a fixed-side selection in the plotting code and a legacy remote copy branch that did not update the destination. Withdraw the affected application speedups, including the 98–99% claim, unless the original measurements can be recovered and matched for work and outputs. The [copy and graph checks](audit.md) answer the semantic question separately from the figure's typography.

### R3 major 2 • Description of the Pocket model

The recoverable evidence identifies the published Pocket-DRAM source and the operation type at 1 KB. The historical simulation cannot be specified reproducibly at the application sizes. A trace source specifies which requests arrive. A storage model additionally needs the operation costs, concurrency behavior and interaction with actual work. The latter details are missing. See R2 other 6 for the proposed disposition.

Author action. Remove synthetic bars whose construction cannot be verified. Explain explicitly which data have been withdrawn, and apply the same correction to the abstract and introduction. Do not reconstruct the original simulation from the four displayed integers.

### R3 major 3 • K-hop and the unsupported-analysis path

An unsupported expression produces an unknown depth and an initial storage recommendation in [Arbiter](../faaspe/lib/arbiter.py). With unknown-analysis exploration enabled, [Profiler](../faaspe/lib/profiler.py) starts sampling immediately and asks for compute first. It alternates sides and collects ten samples per final side before installing the faster median side. A safe redirect may change the side that supplies a sample. The original policy used in the controlled replay rechecks unsupported functions at multiples of 100 total calls, including warm-up. For supported functions it lacks that periodic recheck. In the [revalidated variant](refined.py), 100 actual uses of the installed decision cause a recheck for either category. The evaluation harness explicitly enables unknown-analysis exploration. The library defaults differ.

For both K-hop traces in the [1,000-call study](evidence/t23-b26b938cbebe/derived/metrics_summary.csv), exploration starts represented 1% of measured calls, exploration samples 20%, and calls initially governed by an override 80%. We divide each count by the measured invocation count and report warm-up events separately. A small initiation frequency does not imply negligible exploration cost.

In the [new graph replay](evidence/checked-daa1c3e82f15/arms.jsonl) the analyzer actually encountered an unsupported loop bound. Starting with no warm-up, original FaaSPE had a median of three exploration starts per 240 calls, a 25% sample fraction and a 75% override fraction. Its [median NPL](evidence/checked-daa1c3e82f15/derived/metrics_summary.csv) was 3.165. The graph-specific CacheFanout rule used the cached first adjacency list without exploration and achieved NPL 1.018. It reduced cumulative requester time, although its client p50 of 0.781 ms exceeded forced compute's 0.682 ms. Resolving the remaining work from a supported representation is a separate technique. The analyzer still cannot infer this bound statically.

Author action for Table III and §§III-D, V-B and V-C. Distinguish the recommendation from the first sampled side and from the final execution side. The historical Fig. 6a fixed-side record cannot identify the online settings of that run. Use the complete 300-position trace with the K=1 to K=2 transition for the [short phase-change experiment](evidence/t23-2cc1a0faa003/derived/metrics_summary.csv). The 150-position pilot only covered the first phase.

### R3 major 4 • Concurrency and storage contention

The [concurrency study](evidence/t4-8e148d2e5db6/derived/verified.json) covered 600 trials with 4,859,601 foreground calls and 93,000 background operations. All trials reached the target peak in flight. We observed no foreground errors or timeouts. The following [five-run medians](evidence/t4-8e148d2e5db6/derived/load_summary.csv) are for original FaaSPE on Dynamic Input. The high-load column comes from the middle stage of the real low–high–low sequence.

|Target in flight|Idle completions/s|High-load completions/s|High-load client p50 / p95 / p99 (ms)|High-load storage share|
|---:|---:|---:|---|---:|
|1|381|284|1.85 / 6.09 / 28.37|25.4%|
|4|2,573|789|3.89 / 13.49 / 40.02|76.7%|
|16|5,399|1,012|13.05 / 44.23 / 53.22|71.8%|
|32|5,504|1,221|27.47 / 61.07 / 68.73|60.2%|

Idle throughput increased little beyond 16 in flight, while p95 increased from 3.96 to 7.48 ms. In the depth-8 workload at four in flight, the [route histories](evidence/t4-8e148d2e5db6/derived/deep_routes.csv) show that an existing override kept the original policy on storage throughout high load. Disabling heartbeats reduced p95 from 111.07 to 7.15 ms in independently run trials. This ablation changes both probe traffic and the signal available to the policy. Histories and actual queues also differed.

A [three-repeat follow-up](evidence/t4-51fb53747c5f/derived/load.csv) at the same depth and concurrency compared the modified policy with the original. For 0.5-second stages the high-load p95 medians were 6.62 and 29.41 ms. For 1.5-second stages they were 4.38 and 4.58 ms. Disabling violation-triggered exploration achieved 4.18 ms in the latter case. The benefit depends on the time scale and realized queue.

Author action for §V. Include the [concurrency curves](evidence/t4-8e148d2e5db6/derived/figures/concurrency.pdf) and the time series in R2 other 2. State that each closed-loop lane has its own policy history and shares a heartbeat observation. Throughput counts completions within a stage. Latency follows requests issued within it. The observations cannot establish a single cause of saturation or predict scaling across multiple shards.

In a [matched-probe follow-up](evidence/t4-601ab9bd3f80/derived/verified.json), all policies issued PINGs on a fixed schedule every 50 ms. FaaSPE-Blind ignored the measured signal while retaining the traffic. There were 537,908 foreground calls and 13,950 background FUNC calls, with no foreground errors or missed background slots. In the high phase, median paired goodput change of FaaSPE versus Blind was −0.24%. We cannot attribute the earlier speed difference to a benefit of heartbeat information alone.

We then [separated probe latency from recent executor latency](evidence/t4-1e52cca00c19/derived/load_summary.csv). Under high load, FaaSPE, FaaSPE-NoViolation, Reuse and Arbiter-Ping had median client p99 of 36.44, 3.96, 4.15 and 4.17 ms. Their post-load goodputs were 3,698, 3,441, 3,274 and 3,784 requests/s. Reacting to the larger of a recent slow call and probe excess (Arbiter-Gate) achieved 3.88 ms at high load, yet reduced post-load goodput to 2,197 requests/s. Using the smaller of the two most recent probe excesses (Arbiter-2Ping) achieved 15.88 ms and 3,936 requests/s. The trials reveal a trade-off between overload response and false alarms. These results concern four closed-loop lanes with eight hot reads. We do not extrapolate the new rules to other concurrency levels.

### R3 minor 1 • List-traversal classification

Table I describes the potential access pattern of an application, whereas a particular run has a specified length. Depth 1 performs one read. The historical plotting filter selected a different row, and the audited handler follows a ring of keys. The controlled study explicitly tested lengths 1, 4 and 16 with the same access-count checks on both sides.

The new [J-KV chain](checked.py) follows actual links on a 128-key ring with random starts and lengths drawn from {1, 2, 4, 6, 8, 16}. The [Redis traversal](redis-study.md) uses a 1,000-key ring and reports each length separately. A mixed-length arm and a single-length arm answer different questions. The figure should distinguish them.

Author action for Table I and Fig. 6. Show the tested depth next to each plotted point and describe the ring separately from the graph dataset. Do not infer the historical parameter solely from the prose. See the [workload generator](study.py).

### R3 minor 2 • Traversal order in Algorithm 1

Proposed replacement for §III-C2, p. 4 follows.

> To generate an expression, the analyzer recursively visits the children of each syntax node in depth-first order. It combines their results in postorder. For one read followed by a loop containing one read per iteration, the postfix expression is `1 1 depth * +`. The depth parameter is bound at invocation.

The [new harness](checked.py) invokes the analyzer on the actual Python operation source and additionally rejects storage accesses in conditional predicates. Its [registration records](evidence/checked-daa1c3e82f15/arms.jsonl) show `1 depth *` for the repeated-read and chain kernels, `1 1 +` for copy and no expression for the graph. The example above includes an extra read before the loop and therefore has a different expression.

Author action. Separate [function discovery](../faaspe/lib/ast_analyzer.py) from expression generation. State the limitations of branch counting, recursion and unresolved bounds. The [audited platform registration path](../faaspe/platform/function.py) and the earlier [serial replay](policies.py) use preset profiles. Report the new source analysis as an experiment on four kernels. Verify full registration, analyzer coverage and timing independently before retaining the eight-of-nine coverage statement or the once-per-registration cost in Table VI.

### R3 minor 3 • Language and cross-references

Author action for pp. 2 and 8. Use the plural verb “we use” and format the reference to “Section V-A1” with a space. Update the reference after figure renumbering. Standardize KiB and MiB for binary payloads and retain the source units for historical measurements.

## Author checklist before submission

- Match every claimed change to an actual location in the revised manuscript. Remove these editorial instructions before sending the response. Check for additional editorial attachments.
- Reconcile the abstract, introduction, captions, Tables III–VII and conclusion with the same final data. Separate application measurements, access-pattern tests, injected delay, observed contention, simulations and unsupported claims. Include the strongest controls and the regressions in the main text.
- Check the journal's applicable length limit, abstract, index terms, affiliations, body, references, figure captions, table titles and author biographies. Provide any appendix or supplementary material separately. Avoid color, bold or italics as change markers.
