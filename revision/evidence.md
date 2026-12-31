# FaaSPE 大修证据索引

本索引覆盖 [T0–T5 任务书](../FaaSPE-TCC-Codex.md)。审稿编号与[英文逐条回复草稿](reviewer-response.md)对应，章节指投稿版。已完成实验、建议改稿和已修改稿件是三个不同状态。本文只确认前两项，论文排版、页码和正式回复仍待作者定稿。

**最新补证对应 R1.3、R1.4 和 R3 主 3–4。** [本轮报告和复现入口](revision-progress.md)给出共享 Profiler、真实混合计算、值决定访问次数的敏感性实验与负结果。[主批](evidence/offload-0e506d62fab9/audit/paired_summary.csv)表明短调用序列会放大重复探索成本。[低复用批](evidence/offload-51b9f7d32b6f/audit/paired_summary.csv)中，相对只估在途工作量，增加历史未稳定改善吞吐。正文及修改摘要见[英文草稿](manuscript-revisions.md)。

[七轮追加验证](evidence/offload-f608e7e98165/audit/paired_summary.csv)中，Guarded 相比有历史的串行校准深度阈值，在 header 取得吞吐 +22.76%、p99 降低 11.38%，低复用时降至 +3.90% 和 0.82%。[独立阈值检验](evidence/offload-c96b35a41703/audit/paired_summary.csv)中，已知长度时对 D8 吞吐只高 1.56%，未知长度时相对无历史版本的吞吐变化分别为 −0.42% 和 −0.71%。两批均为 32 个在途请求，不能以整套收益替代单项消融。最新 [105 项测试](evidence/offload-c96b35a41703/tests.txt)和[恢复复查](evidence/offload-7e84a00e0bfa/checked.json)均在 CloudLab 通过。

**优先修改三项主张。** 把缓存和减少传输产生的收益与选择算法的增量分开。保留原 Profiler 输给简单规则的场景。撤下缺少底层记录的历史跨系统百分比，包括依赖旧柱图的 76% 和 98–99% 结论。新数据支持在明确条件下讨论何时选侧、何时反馈有用，以及决策开销何时抵消收益。

[大修实验报告](major-revision.md)讨论算法与投稿风险，[外部基线报告](external-baselines.md)补充后续部署，[测量方法](validity.md)说明计时、参考代价与失效条件。早期 [T0/T1 审计](audit.md)、[T2/T3](T2-T3.md)、[T4](T4.md)和 [Profiler 消融](profiler-results.md)中的“未部署”“下一轮”只描述各自当时的状态。旧版评估可用 `git show db32c67:revision/evidence.md` 查阅。

## 一、从审稿意见定位证据

### R1　系统贡献和放置效果

|编号与状态|可直接核对的证据|修改位置和结论边界|
|---|---|---|
|R1.1　部分支持|[J-KV 接口](../jkv/proto/jkv.proto)、[首次读改道](../jkv/src/cache/cache.cpp)、[Redis 实机实验](redis-study.md)。已有存储可执行受限的服务端遍历和复制。|§I、III-B、IV、VI，Tables II、VII。将 J-KV 定位为可控制两条路径的实验载体。说明版本读写、同分片受信操作、安全改道与负载观测的接口要求。尚无“必须自建”或首创性的证据。|
|R1.2　等计算成本假设有反例|[原模型先导](evidence/t4-875d523a0d23/derived/cpu.csv)、[异构图](evidence/t4-f0948f1a6bd0/derived/figures/heterogeneity.pdf)、[追加消融](evidence/t4-51fb53747c5f/derived/cpu_summary.csv)。存储 worker 限至 25%、深度 1、256 KiB、重计算时，原版、固定差值、Combined-Delta 的执行器 p50 分别为 22.37、15.04、7.87 ms。|§III-C、式 (4)–(6)、§V。两侧计算相等才能消去。固定差值仍会被大小触发覆盖，同配也可能退化。追加消融仅 3 轮，每点 8 次预热、32 次计量，多项修正一起变动。单列[校准成本](evidence/t4-51fb53747c5f/calibration-slow-storage.csv)。|
|R1.3　超限与错放不等价|[严格错误诊断](evidence/t23-b26b938cbebe/derived/diagnosis_summary.csv)、[事件及恢复](evidence/t23-b26b938cbebe/derived/recovery.csv)、[净收益](evidence/t23-b26b938cbebe/derived/benefit_summary.csv)。Dynamic Input 中超限精确率 5.62%，召回率 5.45%，未超限条件下的错误概率 35.47%。原版每千次比 NoViolation 多花 147.61 ms 执行时间。|§III-D、Fig. 8、Tables V–VI。这批预热已安装覆盖决策，测量期无普通窗口更新。逐次诊断不能解释启动探索的事件精度。保留[两种反例测试](test_metrics23.py)和另一组[5% 容差诊断](evidence/checked-950b0cbb326b/derived/violations_summary.csv)。|
|R1.4　增益取决于基线|[固定轨迹表](evidence/t23-b26b938cbebe/derived/metrics_summary.csv)中，Dynamic Input 的远程访问、热缓存计算、Depth+Size、原版执行器 p50 为 7.238、1.633、1.019、1.208 ms。[新输入配对](evidence/checked-2a65c4f86662/derived/savings_summary.csv)中，LearnedAD 在图访问比原版节省 59.98% 请求累计时间，比 K-Only 慢 8.18%，只胜出 1/5 轮。|§V-B–C、Fig. 8。固定路径、命中规则、强启发式、原版与增强逐层比较。图上对无历史 Early 的配对节省为 63.97%。支持静态分析的其他五种输入并未调用访问次数历史，不能把它们的收益都归给学习。|

### R2　部署前提、新颖性和实验有效性

|编号与状态|可直接核对的证据|修改位置和结论边界|
|---|---|---|
|R2 主 1　部分支持|[平台能力和文献依据](platform-evidence.md)、[双机 Cloudburst 验证](evidence/cloudburst-pair-481778312857/verified.json)。计算实例可以远程访问存储。|§I–II。明确哪些是实际平台能力，哪些要求存储运营者预先部署操作。缺少商业 FaaS 开放任意存储端函数的证据。|
|R2 主 2　范围须收窄|[独立身份实验](evidence/t23-b26b938cbebe/derived/low_frequency_summary.csv)每种长度每轮 10 个身份，1、5、20、100 次，无预热。[图前缀](evidence/checked-2a65c4f86662/derived/prefix_summary.csv)前 100 次累计中位数为原版 224.16、LearnedAD 104.19、K-Only 94.37 ms。|§I–II、§V。说明注册、短调用历史与逐调用输入的意义。前缀相互重叠，不同身份共享实现。无容器冷启动或生产生命周期分布，问题也适用于其他存算分离环境。|
|R2 主 3　有条件支持|[Hit、Hit+Size、Hit+Depth+Size 对照](evidence/checked-daa1c3e82f15/derived/savings_summary.csv)、[阈值敏感性](evidence/checked-950b0cbb326b/derived/savings_summary.csv)。[learn](evidence/checked-2a65c4f86662/derived/cache_summary.csv) 的切换点深度恰为阈值 3，LearnedAD 与 Depth+Size 都选存储。|§III、§V。解释命中后为什么仍有串行访问成本。此切换点不能证明在线跟随冷热变化。与 Depth+Size 相比，LearnedAD 在链表仅节省 0.75%，切换时反而慢 0.38%。|
|R2 其他 1　新设置可追溯|[拓扑及默认参数](paper.json)、[T1 输入清单](evidence/manifest.json)、[观测开销](evidence/logging.csv)、[计时细节](validity.md)。|§II-B、§V-A。写出双机单分片、请求端和控制器同机、缓存准备、预热、执行器和客户端口径。原稿 1+6+1 拓扑未重现。|
|R2 其他 2　真实争用已测|[后台生成器](background4.py)、[阶段数据](evidence/t4-8e148d2e5db6/derived/load.csv)、[时间序列](evidence/t4-8e148d2e5db6/derived/figures/switching.pdf)。深读 4 路时，原版前台 FUNC 排队 p50 为 0.013→30.528→0.013 ms，心跳 RTT 为 0.989→51.434→0.911 ms。|§II-B、§V。区分实际到达与完成，并列排队、探针和请求尾延迟。排队仅覆盖到达分片后至派发前。[Dynamic Load](T2-T3.md) 向 FUNC 和 PING 注入 0/2 ms，单列为受控实验。|
|R2 其他 3　待改稿|[实现术语](audit.md)、[分析器](../faaspe/lib/ast_analyzer.py)。|§II–IV 首次出现时展开 Abstract Syntax Tree、Reverse Polish Notation、Optimistic Concurrency Control，统一 OCC 拼写。|
|R2 其他 4　保障缺证|[信任边界](platform-evidence.md)、[OCC 实现](../jkv/src/store/occkvs.cpp)、[协议](../jkv/proto/jkv.proto)。实测主路径为单分片内存 LWW、受信任内联操作。|§III–IV。区分原型与拟议设计。未验证不可信租户隔离、跨分片事务、主备切换、重复写恢复。删除或限定相关保证。|
|R2 其他 5　实机与策略复现均有|[外部系统清单](external-baselines.md)、[Offload 原始策略来源](offload-sources.md)、[J-KV 策略复查图](evidence/offload-3eaa3d4b9f1f/audit/offload.pdf)。存在固定存储优于 FaaSPE-Direct 的场景。|§V、相关工作。按下表分开展示后端内对照、上游服务验证和 J-KV 策略复现。不能推导四个外部系统的整体排名。|
|R2 其他 6　旧模拟缺证，已有替代测量|[Pocket 来源追溯](audit.md)、[上游实测](pocket.md)、[六轮输入复核](evidence/pocket-bec3dabfa787/audit.json)。新部署能在 CloudLab 完成真实读写。|§V-A–B。删去笼统的 AWS 不兼容说法，说明旧模拟缺哪些映射。声明新部署未启用 Kubernetes、弹性分层与 Lambda。|

### R3　原图、回退语义与并发

|编号与状态|可直接核对的证据|修改位置和结论边界|
|---|---|---|
|R3 主 1　标签已核实，历史柱高缺证|[逐柱来源](evidence/history/fig6a_sources.csv)、[双栏标签核对图](evidence/history/fig6a_audit.pdf)。按 Cloudburst、Pocket 顺序，复制为 33、40 ms，K-hop 为 78、80 ms。两个相邻标签在缩图中连读。|Figs. 4、6a、摘要和结论。标签只证明显示整数。旧外部未取整值、重复和单位链不足，另有固定侧筛选、远程复制漏写及 p99 误差线问题。区分单 GET 与完整函数，撤下无依据柱高。|
|R3 主 2　模拟参数未恢复|[溯源记录](audit.md)。Pocket 原论文 Fig. 5 是无负载 1 KB 访问，DRAM PUT/GET 为 437/317 µs。Fig. 6 是 100 个 Lambda 的 1 MB 聚合吞吐。|§V-B、Fig. 6a。仍缺按大小和操作的插值、注入位置、真实 I/O 是否重复计费及排队模型。不得倒推 1 MiB 单次时延，也不能用新实测拟合旧标签。|
|R3 主 3　状态机已核实，旧开关缺证|[原 Profiler](../faaspe/lib/profiler.py)、[旧分母](evidence/history/table_v_audit.csv)、[新图访问记录](evidence/checked-2a65c4f86662/derived/metrics_summary.csv)。未知 RPN 的 Arbiter 建议为存储。打开未知探索即先采计算，再交替采样。原版仅在未知且已有覆盖决策时按总调用序号的 100 倍数重验。|Table III、Table V、§III-D、§V-B。库默认关闭未知探索且 R=0。历史 Random 的完成数为 1/300，无法据此复原 1% 启动率。learn 每轮 400 次，原版启动数中位为 5，启动率 1.25%，探索占 20.25%，覆盖占 79.75%。|
|R3 主 4　并发已测|[600 组核验](evidence/t4-8e148d2e5db6/derived/verified.json)、[并发图](evidence/t4-8e148d2e5db6/derived/figures/concurrency.pdf)。1、4、16、32 路均达到目标峰值，4,859,601 次前台零错误和超时，93,000 次后台 FUNC。|§V。Dynamic Input 空载从 16 路到 32 路仅由 5,399 增至 5,504 次/秒，p95 由 3.96 增至 7.48 ms。单服务线程、共享缓存和事件循环都可能影响结果。|
|R3 次 1　已有补测|[控制点](T2-T3.md)使用 1,000 键环和深度 1/4/16。[新依赖链](checked.py)使用 128 键环和多种深度。|Table I、Fig. 6。深度 1 只读一次。区分函数可能的访问类型与实际试验深度，旧绘图筛选冲突仍存。|
|R3 次 2　待改稿|[AST Analyzer](../faaspe/lib/ast_analyzer.py)、[注册实验](checked.py)。|Algorithm 1 和 Table VI。区分函数发现和生成表达式，后者的递归后序遍历应写为深度优先。只对四个实验内核验证，旧预设表达式不能证明全应用静态覆盖。|
|R3 次 3　待改稿|[逐条修改清单](reviewer-response.md)。|投稿版第 2、8 页改为 “we use” 和 “Section V-A1”，排版后复核引用，区分历史单位和新测量的 KiB、MiB。|

## 二、批次与可比范围

以下数量来自各批清单。[原有](audit.md)的注册、Arbiter、Profiler、缓存与触发路径作为对照。[策略扩展](policies.py)、[反馈消融](refined.py)、[首读和 LearnedAD](checked.py)、[T4](study4.py)及外部适配均通过实验入口运行。“原版”指相应实验环境内复用原决策逻辑，不能据此声称完整复刻投稿版系统。

|批次和类型|配置、结果和使用限制|
|---|---|
|T0/T1　历史取证与双机实测|[运行清单](evidence/runs.csv)、[配对结果](evidence/paired.csv)、[审计命令](audit.md)。论文配置按 1 KiB、大小阈值 128 KiB、γ=1.5、δ=200 µs、W=10、V=5、E=每侧 10、R=100 保存。不同旧脚本的开关有差异。仅作实现核对与最小复现。|
|[T23 全矩阵](evidence/t23-b26b938cbebe/derived/verified.json)　实测与单列注入|24 场景、13 策略、5 轮，常规每轮预热 100、计量 1,000，共 1,317,095 条计量。固定轨迹按位置取两侧各五轮执行器中位数。未知 AD 的默认侧在校准中选择。[阈值扫描](evidence/t23-b26b938cbebe/derived/figures/sweeps.pdf)、[探索诊断](evidence/t23-b26b938cbebe/derived/figures/profiler.pdf)、[低频图](evidence/t23-b26b938cbebe/derived/figures/rare.pdf)。Dynamic Input 与 Load 的输入不同，不能相减推断负载影响。|
|[局部反馈消融](profiler-results.md)　实测与单列注入|[首次](evidence/t23-6fa3898b0898/derived/verified.json)、[扩展](evidence/t23-7fb576e372c2/derived/verified.json)、[缓存](evidence/t23-1e34fbe07020/derived/verified.json)、[300 次确认](evidence/t23-2cc1a0faa003/derived/comparisons_summary.csv)。确认批次中 Reuse 在 Dynamic Input 比原版节省 7.97% 客户端累计时间，仍比 Depth+Size 慢 0.72%。150 次先导未覆盖 K-hop Stable 的后半段。不可拼成同一组重复。|
|[main](evidence/checked-daa1c3e82f15/design.json) 与 [long](evidence/checked-950b0cbb326b/design.json)　实测|常规点分别为 6×240 和 5×1,000，批次分别计入 77,640 和 250,000 次。main 每轮每策略 20 次复制，long 无复制。每臂无策略预热。重新分析后，[远程直连行](evidence/checked-daa1c3e82f15/derived/metrics.csv)的 NPL、准确率、错误和 regret 留空，缓存计算参考不能为绕缓存定价。两批没有 `no_miss` 子表。|
|[lean](evidence/checked-054a39f45453/design.json) 与 [learn](evidence/checked-2a65c4f86662/design.json)　实测|lean 复用 main 输入，6×240，共 77,520 次，关闭两侧 CRC。learn 新种子，5×400，共 107,000 次，恢复 CRC。两批复制每臂各 20 次。CRC 计时内 Python 需编码、拼接，C++ 直接读缓冲区。校准和策略顺序也变了，不能相减当校验成本。[learn 配对图](evidence/checked-2a65c4f86662/derived/savings.pdf)与[校准记录](evidence/checked-2a65c4f86662/frozen.json)中 d=3，训练花费 7.53 秒。|
|[T4 争用](evidence/t4-8e148d2e5db6/derived/load_summary.csv) 与 [异构](evidence/t4-f0948f1a6bd0/derived/cpu_summary.csv)　实测|[配置](t4.json)。并发各通道有独立历史。吞吐按阶段内成功完成数，延迟和存储占比按阶段内发起且成功的请求。真实 CPU 运算配合 worker 配额，未测异构指令集。异构主批有 945 个测量组、3 个校准组，勿把总组数 948 均算作评估。|
|[signal](evidence/t4-601ab9bd3f80/derived/paired_summary.csv) 与 [gate](evidence/t4-1e52cca00c19/derived/paired_summary.csv)　实测|四路、深度 8、热 1 KiB，五轮，低高低每段 1 秒，目标后台速率 25/260/25 次每秒。每 50 ms 同计划 PING，Blind 屏蔽信号。高负载时原版相对 Blind 的配对吞吐变化分别为 −0.24% 和 −0.85%。[gate 图](evidence/t4-1e52cca00c19/derived/figures/signal.pdf)中 Gate 降低高负载尾延迟，恢复阶段吞吐却比原版低 40.59%。早期 NoHeartbeat 同时去掉流量和信号，不能据此单列心跳收益。|

**计时与错误标签。** [checked](checked_report.py) 主指标为每轮请求进程累计时间，含同机 IPC、决策、执行、反馈和返回。每 50 次同步心跳、日志构造和结果核对计入循环墙钟，位于请求计时外。早期 T23 客户端计时可能包含上一次核验和探针。组内节省先算 `100 × (1 − 候选/对照)`，再取跨轮中位数。不能直接用两列中位数相除。不同组共用部署，五至六轮不能支持跨平台推广。

**参考代价。** checked 用每个种子同位置的一对强制执行器时间，噪声大于 T23 的多次参考。NPL 按最终侧参考时间之和除以逐位置最小参考时间之和，平局算正确。另报 5% 容差。[诊断](metrics23.py)中的错误是放置错误，T4 中的错误是请求失败。原版在计算端未命中时可能借用存储端的事后估价。`no_miss` 保留直接下推且未探测缓存的调用，不能当作全热样本。checked 对未知深度固定从计算端开始的 Depth+Size 与 T23 的独立校准流程也有区别。真实争用没有逐请求同时刻的两侧最优标签。

## 三、外部系统的证据等级

|系统与状态|现有证据|不支持的推论|
|---|---|---|
|[Pocket](pocket.md)　上游服务实测|原 Java 元数据及 DRAM 服务，C++ 客户端[补两处返回值](evidence/pocket-bec3dabfa787/client.patch)。[六轮串行 8,160 次](evidence/pocket-bec3dabfa787/summary.csv)。1 MiB 原始数据经 Base64 编码后复制 p50 为 41.402 ms。图 k=1/2 的分轮 p50 中位为 0.192/2.110 ms，p95 为 0.353/14.983 ms。[并发读写](evidence/pocket-bec3dabfa787/concurrent.csv)各 3,392 次，均达到 1/4/16/32 的调用重叠峰值。|六轮输入与 main 匹配，目标为每次新建对象，J-KV 更新版本。并发有屏障，仅核验正确性和调用重叠。新结果与旧 40、80 ms 标签分列。|
|[Cloudburst](cloudburst.md)　上游功能实测|[单机](evidence/cloudburst-6ed43098bff7/verified.json)与[双机](evidence/cloudburst-pair-481778312857/verified.json)各 8,000 次，直接 TCP 和本地 Anna 缓存路径，128 键环，复用 long 的一个 1,000 输入序列。|单执行器，批量提交 1/4/16/32 个 future 未证明相同数量的函数在执行。未重跑历史复制和 K-hop，不能作为完整应用排名。|
|[Redis 6.0.16](redis-study.md)　后端内实测|[固定路径](evidence/redis-fd1c36e0f4e4/summary.csv)五轮 41,000 次，Lua 复制 p50 节省 95.07%，单读慢 13.20%。[策略适配](evidence/redis-3e59c5c01002/summary.csv)另测 36,000 次，Lookup 对固定 Lua 的累计时间节省为均匀 1.87%、浅读占优 8.74%。|无 J-KV 缓存、改道和实时负载。查表与手写深度 2 规则选侧一致。复制隔离性只在无并发写条件下比较，不能推断 FaaSPE 加速比。|
|[Kayak-Loop、ASFP-Ready](external-baselines.md)　J-KV 策略实测|[独立矩阵](evidence/offload-3eaa3d4b9f1f/audit/checked.json)五轮 310 组，317,440 次只读调用，1,841 次回推。[含 CPU 工作、在途上限 64](evidence/offload-3eaa3d4b9f1f/summary.csv)时，固定存储与 FaaSPE-Direct 为 3,953 和 2,175 次/秒。Kayak-Loop 实际峰值中位为 25，p99 为 13.35 ms，未达 5 ms。|[原生环境预检](evidence/offload-preflight/)缺 DPDK 等依赖，原栈未跑。J-KV 版有限流、重算和计时差异，无主动心跳和首读改道。[先导批](evidence/offload-beaa6f1de9d3/verified.json)可能重叠其他任务，缺整组墙钟，勿合并为十轮。|

## 四、复核与尚未完成的交付

1. **最小验证。** 从仓库根目录用 `.\.venv\Scripts\python -B revision\cloudlab.py --run checked-smoke` 在两台 CloudLab 节点构建、测试和回放。[较早回归](evidence/checked-0ae0526c486d/tests.txt)为 93 项，[后续回归](evidence/checked-0253722fa5fb/tests.txt)为 96 项，[后者 1,360 次请求](evidence/checked-0253722fa5fb/verified.json)仅用于验收。测试集有重叠，勿相加。[T1 测试](test_t01.py)含手算 NPL=8/3。
2. **重跑与重分析。** 按 [T1](audit.md)、[T23](T2-T3.md)、[并发与配额](T4.md)、[新策略及信号](major-revision.md)、[外部系统](external-baselines.md)各节命令顺序运行。节点见本地 `faaspe/nodes.txt`。本机仅编排和取回，构建、测试、分析、绘图都在 CloudLab。批次用对应配置、代码哈希和原始数据清单识别，重新发起会创建新目录。
3. **归档和恢复。** `revision/runs/` 未入 Git。Pocket 和 Redis 的逐请求 CSV 已归档。J-KV 大批次公开摘要、清单和哈希，按旧 ID 重分析依赖节点上的原始目录或已恢复的备份。早期本地备份 `t23-b26b938cbebe/t23-records.tar` 和 `t4-8e148d2e5db6/records-v1.tar` 的 SHA-256 见本文件 `db32c67` 版末尾。Offload 的 `--collect` 可重取已完成批次，不能恢复任意中断的实验组。尚未证明从全新节点可逐图恢复全部历史结果。
4. **投稿前。** 复核完整应用输出和多分片边界，或明确缩小结论。将未知访问次数、心跳调度和异构修正分开报告，尚无联合部署的普遍收益证据。核对摘要、Tables III–VII、图注和结论，待正式修订稿排版后补 Summary of Changes、页码和行号。
5. **新混合实验的恢复。** 新增 `--resume-mixed`，从上一批已完成的配对轮次继续。校验代码、数据、冻结校准和已完成原始文件哈希，重跑未完成轮次。此功能只适用新混合驱动，旧实验仍按原脚本重放。
