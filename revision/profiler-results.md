# Profiler 局部增强的 CloudLab 实验记录

[实施前的讨论与设计](profiler-proposal.md) · [原稿与 T0–T4 证据](evidence.md) · [反馈实现](refined.py) · [回放](study.py) · [测试](test_refined.py)

## 结论

建议优先保留按输入分组、探索前的收益检查和单次调用内复用成本估计，继续把原版、NoViolation 和 Depth+Size 列为对照。在另一次五轮短轨迹实验中，Reuse 相对原版的客户端累计时间在 Dynamic Input、注入负载和完整 K-hop Stable 上分别降低 7.97%、6.61%、7.19%，三项均为五轮全部改善。**相对简单基线的收益仍不稳定**。少探索并不总是更好，冷缓存是重要反例。

所有新版本只通过修订实验入口启用。结果来自两台 CloudLab、单分片 LWW、直接调用路径。这里的“原版”是该路径中复用原 Profiler 的 FaaSPE 对照。论文中的多分片系统和外部基线未在此重跑。下列是探索性消融，部分输入用于发现问题。每轮调用数少于原稿 1,000，不能直接替换原图。

## 一、实验设计与版本

|批次|设计|调用数与核验|
|---|---|---|
|[首次消融](evidence/t23-6fa3898b0898/study.json)|8 场景 × 10 策略 × 3 轮，每轮 30 预热加 150 测量|[36,000 条测量，7,200 条预热](evidence/t23-6fa3898b0898/derived/verified.json)，56 项测试通过|
|[扩展输入](evidence/t23-7fb576e372c2/study.json)|9 场景 × 6 策略 × 5 轮，无预热，常规点 240 次|[58,680 条测量](evidence/t23-7fb576e372c2/derived/verified.json)，56 项测试通过|
|[真实争用与配额](evidence/t4-51fb53747c5f/design.json)|30 组争用、162 组真实 CPU、3 组独立校准|[228,265 次前台，9,300 次后台](evidence/t4-51fb53747c5f/derived/verified.json)，73 项测试通过|
|[复用与探索预算](evidence/t23-2cc1a0faa003/study.json)|8 场景 × 8 策略 × 5 轮，每轮 300 次，无预热|[96,000 条测量](evidence/t23-2cc1a0faa003/derived/verified.json)，60 项测试通过|
|[缓存敏感性](evidence/t23-1e34fbe07020/study.json)|5 场景 × 8 策略 × 5 轮，每轮 240 次，无策略预热|[核验](evidence/t23-1e34fbe07020/derived/verified.json)与[测试](evidence/t23-1e34fbe07020/tests.txt)|

T23 各策略使用同批数据与 trace、相同的初始缓存准备、相同的心跳流量与计时。强制执行两侧不允许隐式改道。输入、初态、终态、布尔返回、实际访问及逐位置配对由回放与分析脚本检查。首个批次的预热使用同一轨迹前缀，不能算独立训练。后续 T23 均从空策略状态开始。各批独立校准 Depth+Size，深度阈值依次为 7、6、9、9，未知输入默认计算侧。d=9 超出训练的 1–8 范围，等价于已知训练深度均初选计算。校准波动会改变简单基线的竞争力。只做同批配对，不跨批拼表求加速。

每轮 NPL 按同位置强制侧多轮中位数查表，最终侧参考总成本除以每位置最小成本之和。客户端累计时间覆盖请求端、控制器、回放日志路径和执行。下文节省百分比取每轮 100 × (1 − 变体客户端累计 / 基线客户端累计) 的中位数。比较表中差值均按基线减变体，正数表示节省，wins 只计严格更快的轮次。放置准确率、执行器和客户端尾延迟分开报告。多次请求具有关联性，五轮胜出也不能替代更大规模的独立重复。

### 逐项修改

|版本|变动及适用边界|
|---|---|
|Revalidated|每次安装后按实际使用 R=100 次重验，支持 RPN 也生效。保留原未知分析首样本，便于单独检验计数规则。|
|Bucketed|仅细化函数历史。按已知访问深度分组，≥8 合并。未知分析按调用参数 K=1、K≥2 或未知分组，不读取键、邻接度和真实大小。|
|Guarded|保留最近 W=10 个可评估普通样本至少 V=5 次超限的条件。再要求当前侧近期中位数超过另一侧估计至少 100 μs 加其成本的 10%。侧别改变及改道清窗。已知 AD 的两侧样本中位数差未超过同类余量时不固定选择。|
|AdaptiveOverride|按实际使用次数重验。当估计负载与探索开始时的差值绝对值达到 max(500 μs, 两侧样本中位数差绝对值) 时，丢弃该选择或中止正在进行的采样。只看单次最新观测，尚无连续多个心跳的滞后控制。|
|Combined|组合分组、收益检查和失效。上述有保护的采样每轮最多 3E 次调用，按最终执行侧收集每侧 E=10 个样本，未收满即放弃本轮。未知 AD 缺少模型时仍用经验较快侧并重验。|
|Reuse|同一调用内复用一次 Arbiter 解释结果。执行后仍按实际大小和缓存状态重算。与 Combined 的等价性测试使用相同观察序列。实测分开运行，时延噪声仍会改变后续状态。|
|Budget|在 Reuse 上将 E 从每侧 10 减至 3。其余超限阈值和 R 不变。|
|Selective|在 Budget 上，仅当近期普通计算侧样本中至少 V 次出现缓存未命中，才允许由超限启动双侧探索。未知 RPN 的初始采样、存储侧超限及周期重验不受此门槛限制。仅用于缓存补测。|

余量为本轮提前设定的试验参数，尚未跨平台校准。各变体复用 [原反馈状态机](../faaspe/lib/profiler.py) 和 [T1 观测](observe.py)。事件按身份与输入桶跟踪。`guard_rejected` 和 `miss_guard` 是条件拒绝次数，一个持续超限的窗口可能被多次检查。`sample_cap` 记录采样不足，`load_expired` 也包括丢弃采样，不能把这些计数解读为成功纠错次数。

## 二、首次消融和独立输入

[首次全表](evidence/t23-6fa3898b0898/derived/metrics_summary.csv) · [配对差](evidence/t23-6fa3898b0898/derived/paired_savings.csv) · [图](evidence/t23-6fa3898b0898/derived/figures/profiler.pdf)

|场景|原版 NPL|仅重验|仅分组|仅检查收益|自适应失效|Combined|NoViolation|
|---|---:|---:|---:|---:|---:|---:|---:|
|Dynamic Input|1.236|1.225|1.027|1.000|1.214|1.000|1.000|
|Dynamic Load，0/2 ms 注入|1.231|1.404|1.175|1.000|1.092|1.000|1.000|
|深度 3–7 混合|1.006|1.062|1.019|1.006|1.064|1.024|1.006|

这两条动态轨迹上，单独恢复重验没有解决问题。仅检查探索收益已接近关闭超限的结果。Combined 相对原版每轮客户端累计时间分别少 18.22 和 18.93 ms，但相对 NoViolation 分别多 4.56 和 8.57 ms。固定深度 3 这次未复现此前严重退化。深度 3–7 上 Combined 还增加了探索。**第一批 Stable 仅覆盖前 150 条 K=1，请用后面的 300 条批次评价阶段变化。**

[扩展输入汇总](evidence/t23-7fb576e372c2/derived/metrics_summary.csv) · [低频明细](evidence/t23-7fb576e372c2/derived/low_frequency_summary.csv) · [图](evidence/t23-7fb576e372c2/derived/figures/profiler.pdf)

- 冻结参数后，使用种子 91273 打乱深度 1–8、16–256 KiB 每 16 KiB 一档的组合，以及从原图筛选的投影出度 0–1、2–4、5–12 的节点。低频点每档六个独立身份，分别调用 1、5、20、100 次，逻辑相同。
- 新图轨迹上 Combined 的 NPL 为 1.236，优于原版 1.379 和 Depth+Size 1.302，但客户端累计中位数分别为 294.02、292.95、261.04 ms。低 NPL 未能抵消实际路径成本。新大小扫描中三者 NPL 均为 1.236，固定大小阈值留下明显损失。
- 混合深度的决策与更新平均开销取跨轮中位数，Combined 约 151 μs，原版约 113 μs，Depth+Size 约 31 μs。因此下一批加入单次调用复用和较小探索预算，检验是否能把放置收益转化为客户端收益。

## 三、完整阶段切换与轻量版本

[逐轮指标](evidence/t23-2cc1a0faa003/derived/metrics.csv) · [配对节省与 IQR](evidence/t23-2cc1a0faa003/derived/comparisons_summary.csv) · [对照图](evidence/t23-2cc1a0faa003/derived/figures/profiler.pdf)

|300 次调用场景|原版 NPL|Reuse NPL|Reuse 相对原版节省客户端累计时间|获胜轮数|
|---|---:|---:|---:|---:|
|Dynamic Input|1.229|1.000|7.97%|5/5|
|Dynamic Load，注入|1.207|1.000|6.61%|5/5|
|K-hop Stable|1.542|1.367|7.19%|5/5|
|K-hop Random|1.468|1.428|3.55%|3/5|
|新混合深度|1.211|1.017|1.96%|4/5|
|首次 GET 全冷|1.036|1.079|−5.50%|1/5|
|首次 GET 半热|1.113|1.118|−4.39%|0/5|
|首次 GET 全热|1.407|1.170|6.94%|4/5|

Reuse 在 Input 和 Load 的决策与更新开销分别约 133、136 μs，Combined 为 152、160 μs。相对 Depth+Size，Reuse 在这两条轨迹上仍慢 0.72% 和 5.04%，也没有超过 NoViolation。K-hop Stable 的 p95 配对差约 2.10 ms，Reuse 优于原版，但累计仍比 Depth+Size 多 6.02%。缩减探索在 Stable 上把探索样本中位数从 80 降到 24，NPL 却从 1.367 升到 1.397。没有证据支持全局缩小 E。

在缓存试验中，每个请求使用独立键，执行三次同键 GET。初始化 PUT 后清空缓存，再按名单读取指定比例的键。计算侧实测逐次检查首次 miss 数及总访问数。0%、50%、100% 指**首次 GET 的预置命中比例**，与全部 GET 的命中率不同。全冷时 NoViolation 的 NPL 为 1.609，原版为 1.036。全热时次序反转，NoViolation 为 1.005，原版为 1.407。这给出了应当保留在线反馈的实际理由，也促成下一个实验。

## 四、未命中门槛的补测

[固定比例与切换](evidence/t23-1e34fbe07020/derived/metrics_summary.csv) · [逐阶段表](evidence/t23-1e34fbe07020/derived/cache_phases_summary.csv) · [冷热切换图](evidence/t23-1e34fbe07020/derived/figures/cache-switch.pdf) · [配对收益](evidence/t23-1e34fbe07020/derived/comparisons_summary.csv)

观察到全冷和全热的反转后增加 Selective。新种子 67523，独立初态，固定深度 3、1 KiB，240 次测量。以下为中位配对节省，负数为变慢。该表同时列出对原版、关闭超限、简单基线的差异，不能把全部收益归给未命中门槛。

|预置首读命中|Selective NPL|相对原版|相对 NoViolation|相对 Depth+Size|
|---|---:|---:|---:|---:|
|0%|1.038|−1.40%|25.51%|22.72%|
|25%|1.065|−1.37%|17.97%|12.34%|
|75%|1.124|1.31%|−0.54%|−14.84%|
|100%|1.003|11.66%|−2.44%|−19.98%|
|冷 → 热 → 冷|1.167|−1.47%|12.01%|6.63%|

在全冷及 25% 首读热时，Selective 对 NoViolation 和 Depth+Size 均五轮全胜，原版自身也很有效。75% 首读热时，Selective 相比只缺该门槛的 Budget 将探索样本中位数从 15 降到 0，NPL 从 1.166 降到 1.124，但客户端累计中位数由 349.23 增至 352.21 ms。配对后对 Budget 的节省在 0%、25%、75%、100% 预置命中和冷热切换中分别为 +0.60%、−0.32%、−0.71%、−0.76%、−1.34%。未命中门槛本身没有显示稳定净收益。

切换场景每段 80 次。Selective 存储执行占比依次为 90%、42.5%、48.75%，最后一段 NPL 1.268。Budget 同期为 90%、42.5%、87.5%，最后一段 NPL 1.058。固定的 100 次重验周期超过单个阶段，且在存储执行期间观察不到本地缓存命中。旧经验可能延续到下一段，较严格的重新探索条件也可能推迟恢复。这里尚未独立识别两者的因果贡献。**保留 Selective 为消融，不建议全局要求未命中。**

## 五、真实争用与计算差异

[真实负载汇总](evidence/t4-51fb53747c5f/derived/load_summary.csv) · [逐轮实测](evidence/t4-51fb53747c5f/derived/load.csv) · [阶段图](evidence/t4-51fb53747c5f/derived/figures/feedback.pdf)

保持深度 8、1 KiB、4 个在途请求。独立进程按 25 → 260 → 25 次/s 向同一分片发送真实 FUNC。每组连续运行，三个阶段等长，不重置策略。每个并发通道独立维护历史。没有 2 ms 注入。

|单段时长|原版高峰 p95|Combined 高峰 p95|NoViolation 高峰 p95|原版 → Combined 高峰吞吐|原版 → Combined 存储占比|
|---|---:|---:|---:|---:|---:|
|0.5 s|29.41 ms|6.62 ms|7.72 ms|588 → 998 次/s|100% → 24.45%|
|1.5 s|4.58 ms|4.38 ms|4.18 ms|880 → 1,128 次/s|100% → 3.31%|

每格为三轮中位数。0.5 s 时 Combined 高峰 p95 三轮均低于原版。1.5 s 时 NoViolation 的 p95 更低且吞吐更高。长阶段原版逐轮 p95 在 4.20–96.20 ms 间变化，各组实际后台排队也不同。只能说明改变了决策和实测表现，不宜归因于某一个开关或宣称固定倍数的提升。真实争用未构造离线 Oracle。

[异构逐轮结果](evidence/t4-51fb53747c5f/derived/cpu.csv) · [汇总与 IQR](evidence/t4-51fb53747c5f/derived/cpu_summary.csv) · [同配校准](evidence/t4-51fb53747c5f/calibration-equal.csv) · [存储侧受限校准](evidence/t4-51fb53747c5f/calibration-slow-storage.csv)

再次使用真实 120 万次 CPU 运算，cgroup 配额为双侧 100%、存储侧 25% 或计算侧 25%。每配置独立训练每侧 12 次，测量每轮 8 次预热加 32 次测量，三轮。新增 Combined-Delta 只在两侧配额相同时把两侧计算成本取同一中位值，从而消去可能由采样波动造成的 Δ，异配沿用实测差。这个约束只适用于此次同型号、同配置的对照，未覆盖混合硬件。

[成本保护代码](study4.py)对同键重复 GET 用已知深度、最新负载和计算成本，查找第一个使预计传输节省覆盖存储成本及余量的大小桶。由 [J-KV 缓存](../jkv/src/cache/cache.cpp)在实际大小已知时判断。阈值不得低于原 128 KiB，只有首个安全 GET 可改道。不满足时继续计算侧。未建模任意业务的已完成工作和副作用，不能推广到任意函数中途迁移。此改道保护用于 T4 的 Combined 与 Combined-Delta，T23 保持原有安全阈值以分离反馈影响。

|场景|原版错放率|旧 FaaSPE-Delta 错放率|Combined-Delta 错放率|旧 Δ → 新 Δ executor p50|
|---|---:|---:|---:|---:|
|同配，深度 1，1 KiB|28.13%|100%|0%|5.69 → 4.09 ms|
|存储受限，深度 1，256 KiB|100%|100%|0%|15.04 → 7.87 ms|
|存储受限，深度 5，1 KiB|28.13%|0%|0%|11.77 → 11.11 ms|
|计算受限，深度 5，1 KiB|25%|0%|0%|5.67 → 5.93 ms|

这些错放率按同轮强制侧中位数差超过 5% 判定。九个配置输入组合的修正版均未观察到超过容忍带的错误，但执行时延并非处处降低。重计算桶一次校准约 179–377 ms，未计入上述 p50。组合修正同时改变了反馈、同配校准与改道，无法把全部收益归因给 Profiler。原算法保持可独立运行。

## 六、改稿和下一步判断

1. 保留式 (6)，明确超限只是单侧模型误差。增加输入桶和收益门槛，并在 Table III 区分建议侧、探索、实际改道与退出。R1 的关键证据应包含全冷、全热的收益反转。
2. 论文应把 Reuse 与原版、NoViolation、Depth+Size 并列，完整披露 CPU 开销和负例。现阶段不建议把 Budget、Selective 或 Δ 升格为默认路径。多档大小实验的损失和客户端额外开销仍然明显。
3. 后续重点检验多个独立输入种子、更长稳态与多次切换、未见 CPU 配额和实际应用。应加入轻量的命中历史基线，分离历史分组、校准和改道的收益。若真实应用上仍无法超过简单基线，应收窄贡献范围。
4. 本轮是双机验证，受短轨迹、固定执行路径、共享控制器、波动的独立校准和有限轮数约束。备份传输与部分后续批次存在时间重叠，使用管理网络，未测其主机开销。未修改论文和默认生产策略。外部系统公平性、原始 Fig. 6a 数据、威胁模型及全规模复现仍见[前期报告](evidence.md)。

## 七、复现与原始记录

从仓库根目录按需逐条执行。项目 venv 仅读取 `faaspe/nodes.txt`、静态检查和发起 SSH。依赖与节点准备见 [T2/T3](T2-T3.md) 和 [T4](T4.md)，后者需要 systemd 及 cgroup v2。所有测试、编译、采集、聚合和绘图在 CloudLab。新批次写入新目录，避免共用端口的采集任务同时运行。

```powershell
.\.venv\Scripts\python -B revision\cloudlab.py --run t23-profiler
.\.venv\Scripts\python -B revision\cloudlab.py --run t23-holdout --keep-raw-remote
.\.venv\Scripts\python -B revision\t4cloud.py --run feedback --keep-raw-remote
.\.venv\Scripts\python -B revision\cloudlab.py --run t23-confirm --keep-raw-remote
.\.venv\Scripts\python -B revision\cloudlab.py --run t23-cache --keep-raw-remote
```

已有批次保留在节点时，以下命令写入独立分析目录，原始日志不变。其他批次替换为对应 ID 即可。

```powershell
.\.venv\Scripts\python -B revision\cloudlab.py --analyze t23-1e34fbe07020 --keep-raw-remote
.\.venv\Scripts\python -B revision\t4cloud.py --analyze t4-51fb53747c5f --keep-raw-remote
```

T23 四批均使用最终脚本从原始记录另存分析结果，每批通过 49 项复核测试。重建的 `verified.json`、`raw.sha256` 和 `paired_savings.csv` 与采集时产物逐字节一致。统计脚本哈希见 `analysis.sha256`。各批目录下 `source.json` 记录采集源码哈希，`derived/raw.sha256` 记录逐文件校验和。`metrics.csv` 逐轮，`comparisons_summary.csv` 逐场景和策略对，`cache_phases_summary.csv` 按冷热阶段，T4 的 `load.csv` 和 `cpu.csv` 分别记录真实争用与 CPU 实验。采集脚本、分析脚本可能属于不同提交，以实际哈希为准。原始日志未提交公开仓库，`--keep-raw-remote` 只取回汇总等小文件，释放节点前需另存原始日志。

|本地备份，相对 `revision/runs/`|范围|SHA-256|
|---|---|---|
|`t23-6fa3898b0898/output.tar.gz`|首次消融完整输出|`5c651fb55eb2f6b6c3e3f2eb02780c8ea64a68d58210015e8066dc0cf3999058`|
|`t4-51fb53747c5f/feedback-records-v1.tar`|扩展输入、真实争用与配额、复用及预算三个批次的原始日志|`572997ba853dde8d1ab902dfb6ff4bb0124aaf5e2875e46b5c83301407e9efb7`|
|`t23-1e34fbe07020/cache-raw-v1.tar`|缓存敏感性原始日志|`8fd2a54e58bfc184a44a74137865f3a5522c3dfced8671ac49c6365fc2a8c9a7`|
