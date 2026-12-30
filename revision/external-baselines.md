# 外部系统部署、并发与策略复现

## 现在可以运行什么

原有 [T4](T4.md) 已支持多请求在途。旧的 [benchmark](../faaspe/lib/bench_util.py#L92-L110) 用固定概率替代 Kayak 和 ASFP，另一个 [Kayak 文件](../faaspe/lib/kayak.py) 没接入该路径。旧 Fig. 6a 中的 Pocket 依赖历史模拟。旧入口及其默认值保持原样。下面的新增入口都在 CloudLab 上构建和运行。

|对象|部署和执行方式|通过的检查|可以据此回答的问题|
|---|---|---|---|
|[FaaSPE / J-KV](T4.md)|一台请求端兼缓存，一台单分片存储。原 T4 以请求 ID 匹配应答|原有 600 组达到 1、4、16、32 的目标在途峰值。新增策略实验另测 64|排队、心跳及吞吐如何随负载变化。单个工作线程仍串行服务|
|[Pocket](pocket.md)|作者的 Java 元数据和 TCP DRAM 服务，另一台主机运行原生 C++ 客户端。客户端构建副本补两处缺失的返回值|6 轮 8,160 次串行计时，另有 3,392 PUT、3,392 GET。每个并发度的两种操作均达到 1、4、16、32 的预期重叠峰值|固定容量 DRAM 下真实读写、复制、图遍历能否执行。未部署弹性分层、Kubernetes 或 Lambda|
|[Cloudburst](cloudburst.md)|上游调度器、执行器、Anna 内存存储以及可选的 Anna 缓存。已跑单机和计算存储分离两种拓扑|[单机](evidence/cloudburst-6ed43098bff7/verified.json)和[双机](evidence/cloudburst-pair-481778312857/verified.json)各 8,000 次。TCP 与 IPC 分别按 1、4、16、32 批量提交 future|能够跨节点调用并正确取回结果。只有一个执行器，批量提交数不能代表同时运行的函数数|
|[Kayak-Loop](offload_control.py)|在真实 J-KV 上重写客户端的请求窗口和下推比例反馈|记录并重放每次更新和逐请求路由，分别报告在途上限和实际峰值|在这套传输和调用开销下窗口如何收缩、是否满足 p99 目标|
|[ASFP-Ready](../jkv/src/communication/offload.hpp)|J-KV 服务线程按访问点让出执行权，过载时把已读前缀发回客户端，客户端从头执行|核对每次回推的队列、耗时、决策边界、键序、版本和剩余 GET 数|能否触发真实回推，回推后是否得到相同结果。仅覆盖初始化后只读的函数|

**原生 Kayak 和 ASFP 仍未部署。** [上游审计](offload-sources.md)列出了两篇论文、固定版本的代码链接、ASFP 的 ATC'20 标签以及[两机诊断](evidence/offload-preflight/)。两台机器的干净检出均在 DPDK 头文件 `rte_config.h` 处失败，工具链和预留大页也不齐备。上游脚本指定的网卡名称与现有环境不匹配。没有重绑实验网卡、修改内核、接管管理网或把依赖检查写成全栈运行结果。本文将两种重实现命名为 Kayak-Loop 和 ASFP-Ready，图注应注明 “J-KV policy adaptations”。

## 从仓库根目录复现

使用 PowerShell 和已有 `.venv`。本地负责静态检查、打包、编排 SSH 和取回文件，测试、编译、运行、分析和绘图均在节点完成。`faaspe/nodes.txt` 的第一个节点负责请求和计算，第二个节点负责存储。脚本按当前的私网地址 `10.10.1.1` 和 `10.10.1.2` 编写。请求节点复用 `~/t01-env`，Cloudburst 使用独立依赖环境。仅用于受信任的实验私网。各项依次运行，避免端口冲突和 CPU 竞争。脚本按批次创建新目录，正常结束时退出本次服务，不留常驻服务。

### 最小验证

```powershell
.\.venv\Scripts\python -B revision\offload_cloud.py --run smoke
.\.venv\Scripts\python -B revision\pocket_cloud.py --run smoke
.\.venv\Scripts\python -B revision\cloudburst_split.py --run smoke
```

如需检查原来的 J-KV 路径，运行 `.\.venv\Scripts\python -B revision\cloudlab.py --run checked-smoke`。本次[回归测试](evidence/checked-0253722fa5fb/tests.txt)通过 96 项，另外[128 组、1,360 次调用](evidence/checked-0253722fa5fb/verified.json)完成输入、访问、CRC、计时和最终状态核对。新策略实验的 21 项测试与这套测试有重叠。

### 完整运行和独立复查

```powershell
.\.venv\Scripts\python -B revision\offload_cloud.py --run matrix
# 将示例 ID 换成上一步打印的 offload ID。smoke 同样可以复查。
.\.venv\Scripts\python -B revision\offload_cloud.py --verify offload-3eaa3d4b9f1f
.\.venv\Scripts\python -B revision\pocket_cloud.py --run full
# 无参数时复查随仓库归档的 full。复查新批次时在脚本名后传入 revision/runs/pocket-<id>/client/output
.\.venv\Scripts\python -B revision\pocket_verify.py
.\.venv\Scripts\python -B revision\cloudburst_split.py --run verify
.\.venv\Scripts\python -B revision\cloudburst_cloud.py --run verify
# 原有低高低负载实验，独立执行
.\.venv\Scripts\python -B revision\t4cloud.py --run contention --keep-raw-remote
```

如果实验已经完成而数据下载中断，可以直接重新取回这一批。以下命令仅传输汇总、校验清单、配置和日志。去掉 `--keep-raw-remote` 可取回逐请求原始文件。这个选项也能用于 `--run matrix`。每次取回都写至新的 `collect-<id>` 子目录，服务不会重新启动。远端必须仍保留对应的 `output/verified.json`。

```powershell
.\.venv\Scripts\python -B revision\offload_cloud.py --collect offload-3eaa3d4b9f1f --keep-raw-remote
```

- `revision/runs/offload-<id>/output/` 保存 `design.json`、每组的 `arms.csv`、逐次记录 `raw/*.jsonl.gz`、原始记录哈希、校准和控制事件。`metrics.csv` 按轮，`summary.csv` 跨轮取中位数及 IQR。`--verify` 读取请求端仍保存的 `projects/offload-<id>`，在新建的 `audit-<id>/results/` 产生 `checked.json`、`checks.csv`、`offload.pdf` 和 `offload.png`。归档保留汇总、清单和哈希。若节点回收，保留本地 `revision/runs` 中的原始包，或重新运行新批次。
- Pocket 的 `client/output` 和 `store/output` 分开保留。`pocket_verify.py` 会把选定的原始数据、参考清单和图输入发往请求节点复查，返回 `pocket-audit-<id>/audit.json`。[依赖、配置、原始记录](pocket.md)包含 2 GiB tmpfs、客户端兼容补丁与计时范围。
- Cloudburst 双机输出位于 `revision/runs/cloudburst-pair-<id>/verify-<batch>/{client,store}/output/`。保留调用记录、执行器类型、端口、双向连接和进程退出结果。单机结果位于 `revision/runs/cloudburst-<id>/output/`。[部署说明](cloudburst.md)还列出先编译后重用的方式、CPU 26–31 和版本约束。

## 两种策略如何比较

[实验入口](offload_cloud.py)为远端副本单独设置 `FAASPE_OFFLOAD`，未设置时仍走原 J-KV 代码。[驱动](offload_study.py)随机化每轮策略和上限的顺序。同一轮同一场景在各策略间共享输入、初始数据、LWW、计时器和算术内核。64 键只读环中每个值为 100 字节，前 9 字节给出下一跳。版本固定为 1。随机深度 2、4、8，read 每跳 0 次循环，cpu 每跳 24,000 次真实整数运算。每次校验终点及独立 Python 参考计算的 32 位结果，最后绕过缓存读回所有值及版本。未注入延迟。

- Remote-GET 由计算端逐跳远程读，Storage 以一次 FUNC 在存储端完成。FaaSPE-Direct 调用原 Arbiter 和 Profiler 的选择及反馈接口，每条并发通道各有历史。计算端走同一远程读路径。FaaSPE-Hot 单列为使用预热缓存的敏感性对照，每次本地读确认命中。两者使用已知深度，负载信号固定为零。此处没有主动心跳或首读重定向。动态负载的证据见 [T4](T4.md)。
- Kayak-Loop 初始窗口为上限和 16 中较小者，初始下推概率为 100%。按完成事件检查 5 ms 和 50 ms 两个更新周期，用最近至多 100 个完成样本估计尾延迟。时钟、采样门限、窗口上限与原生版本有差异。单独记录 5 ms 的实验目标和上限 32 时论文使用的 200 µs。窗口收缩后，即使配置上限相同，实际负载也可能不同。
- ASFP-Ready 按论文的判据实现。每次最多收 32 个请求，当旧任务和新请求各至少 16 个且上一轮服务 CPU 时间超过本轮派发 CPU 时间时，检查旧任务。若已读 n 个值且计算时间 `c ≥ (n−1)D−I`，将未完成任务的有序读集发回。客户端重算已读前缀的计算，并为余下每跳发送真实 GET。D 是服务端 GET 的线程 CPU 时间中位数，I 是空 FUNC 相对 GET 的非负增量。两者各丢弃 10 次后保留 100 次，含接收、解析和应答构造，不含发送。该近似没有复现 Splinter 的事务验证，开源代码和论文的过载条件也有差异。
- 计时从协程进入到反馈结束。Kayak 的准入等待、随机抽签及完成后的窗口更新位于该请求延迟之外，FaaSPE 的选择和反馈位于请求内。组吞吐以全部完成数除以组墙钟时间，包含调度、策略更新与答案检查，不包含预先生成参考答案和写盘。实际峰值取半开调用区间的最大重叠数。存储占比按最终完成位置计，回推后算计算端。遇到超时、错误输出或不一致即终止该批，零错误仅描述完成的批次。
- [复查脚本](offload_verify.py)检查原始文件哈希、轨迹、返回、路由与回推条件，重放随机决策和控制器反馈，并重新计算重叠峰值、分位数和汇总。控制器重放复用了实现代码，能检测日志与执行不一致。它不能证明算法与作者实现等价。

## 独立运行的结果

本次采用提交 `e8b3029` 的代码，在 Pocket、Cloudburst 和回归检查结束后单独运行 [offload-3eaa3d4b9f1f](evidence/offload-3eaa3d4b9f1f/)。两类输入 × 五轮 ×（六种策略 × 五个上限 + 一组 200 µs 对照）= 310 组，每组 1,024 次。没有并行启动其他实验，也未测量系统中全部背景进程。[在线核对](evidence/offload-3eaa3d4b9f1f/verified.json)和[离线复查](evidence/offload-3eaa3d4b9f1f/audit/checked.json)均通过。317,440 次调用无错误，实际峰值为 64。[各组清单](evidence/offload-3eaa3d4b9f1f/arms.csv)保留墙钟起止，复查覆盖吞吐及平均在途数。[校准](evidence/offload-3eaa3d4b9f1f/calibration.csv)得到 D 为 47,361 ns，I 为 10,080 ns。后续增加的下载恢复选项只涉及 SSH 编排。

下表摘自[五轮中位数和 IQR](evidence/offload-3eaa3d4b9f1f/summary.csv)，给出纯读上限 32 和增加 CPU 工作后上限 64 的两个观察点。每格为完成数/秒与 p99 毫秒。两列负载和上限同时变化，按列比较。完整的[逐轮数据](evidence/offload-3eaa3d4b9f1f/metrics.csv)及[图](evidence/offload-3eaa3d4b9f1f/audit/offload.pdf)覆盖全部上限。图中 Kayak-Loop 目标为 5 ms。

|策略|纯读，上限 32|每跳增加计算，上限 64|
|---|---:|---:|
|Remote-GET|2,266 / 21.94|1,554 / 65.68|
|Storage|9,983 / 2.57|3,953 / 27.87|
|FaaSPE-Direct|3,265 / 25.66|2,175 / 67.14|
|FaaSPE-Hot|3,232 / 26.69|2,180 / 68.19|
|Kayak-Loop|8,677 / 2.84|1,092 / 13.35|
|ASFP-Ready|9,252 / 2.89|2,990 / 59.17|

1. **存储端固定执行是强对照。** 两个观察点中 FaaSPE-Direct 最终在存储执行的份额分别只有 58.6% 和 42.3%。小对象命中缓存也未补回差距。每条通道有独立历史，固定 1,024 次时并发越高，每条通道平均获得的样本越少。该设计同时改变排队和学习机会。要分离这两个因素，需再做固定每通道请求数、共享历史和固定位置的对照。
2. **回推可以减少存储端完成的比例，代价包括重算与额外读。** 1,841 次回推中，上限 32 只在五轮中的两轮各发生 16 次，其余 1,809 次均在 CPU 场景的上限 64 发生。纯读没有回推。以同一场景的 ASFP 调用为分母，CPU 上限 64 时为 1,809/5,120。该条件的五轮回推次数中位数是 379，存储完成占比中位数 63.0%。与 Storage 相比，ASFP-Ready 的 p99 更高，吞吐更低。不能将回推次数本身当成收益。
3. **窗口收缩的代价必须可见。** [反馈日志](evidence/offload-3eaa3d4b9f1f/controls.csv)有 8,790 次窗口检查和 969 次比例更新。CPU 上限 64 时 Kayak-Loop 的实际重叠峰值中位数只有 25。它的 p99 低于固定存储，但仍超过 5 ms，并且吞吐减少。上限 32、目标 200 µs 时，两种输入各五轮都未达标，纯读和 CPU 的 p99 中位数为 3.536、9.600 ms。不能报告为在 200 µs 约束下的吞吐优势。

**检查无回推条件也很重要。** CPU 上限 16 时，两组各轮都不可能同时满足两个 16 的门限，ASFP-Ready 与 Storage 实际都在存储执行。吞吐中位数仍有差异，分别为 3,923 和 3,515 次/秒，IQR 宽度为 413 和 208。该差异无法归因于回推。单次部署随机顺序的五轮测试仍受运行时波动影响。论文如需估算回推的净效应，应增加多次独立部署，交错运行相同请求入口的开关对照。

另保留[先导矩阵](evidence/offload-beaa6f1de9d3/verified.json)及[复查](evidence/offload-beaa6f1de9d3/audit/checked.json)。它也完成 317,440 次，1,792 次回推，零错误。早期运行可能与其他部署任务重叠，缺少组墙钟起止，无法从逐请求记录独立复算吞吐。旧设计文件中 `config` 是原策略的默认值，实际并发、调用数和对象大小以实验循环和逐请求记录为准。新批次已将默认值改名为 `policy_defaults` 并显式记录实际参数。两批重放同一组输入，不合并成十轮独立实验。

## 对论文及审稿回复的影响

**R1 和 R2 的系统比较。** 上游 Cloudburst 是实机调用证据。重复一个 1,000 输入的链式读取序列可检查应答顺序和 CRC，不能将 16,000 次调用视作 16,000 个独立样本。Pocket 具有不同的对象语义和计时边界。跨系统图表应分面展示，控制器收益仍以 J-KV 内相同路径的配对实验为依据。

**R2 其他 6、R3 主 1–2。** [Pocket 实测](evidence/pocket-bec3dabfa787/summary.csv)中 1 KiB GET / PUT 的六轮 p50 中位数为 0.381 / 0.487 ms，1 MiB 为 13.366 / 17.665 ms。1 MiB 原始数据编码后为 1,398,104 字节，实际 GET 后 PUT 新对象，复制 p50 为 41.402 ms。每次额外读回核对。六轮的源字节和图输入都匹配 checked-main。按 [k 分层](evidence/pocket-bec3dabfa787/audit.json)，k=1 的 p50 / p95 为 0.192 / 0.353 ms，k=2 为 2.110 / 14.983 ms。混合 p50 的 0.341 ms 会掩盖差异。继续撤下旧模拟的定量结论。即使新复制值接近历史 40 ms，也无法据此还原旧模型。Fig. 6a 的[四个独立标签](audit.md)和新实测属于不同证据。
