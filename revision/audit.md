# T0 / T1 实现与证据审计

下文审计历史实现与旧图。新增的 [Pocket、Cloudburst 部署与 Kayak、ASFP 策略实验](external-baselines.md)有独立批次和原始记录，不能用来填补旧图缺失的观测。

基线 `c21923272585fa4b01438a05fceafaa2eb2b5339`。核对任务书、当前仓库、`docs/revision-gap-audit.md` 指向的同级目录 `../Paper-prototype/FaaSPE/`（下文 P）和 P/scripts/draw.py 指向的 `../data-archive/NDPFaaS/`（下文 A）。P/paper.aux 将 ev_data_size、ev_real_app_light、ev_ablation_top、placement_quality 分别编号为 4、6a、8、V。论文目录只读。本地只做静态检查与 SSH 编排。原始 CSV、节点清单、默认构建与原策略均保留。

## 一、Fig. 6a 的四个标签（R3 主 1、2）

**可以确认是四个独立整数标签。** P/paper.pdf 和 P/figures/ev_real_app.pdf 的压缩内容流中，四个独立 `TJ` 操作数均处于 y=237.973。下表的顺序由 P/scripts/draw.py 的 `draw_eval_realistic_app` 确定。原始中位数未找到，不能由显示整数反推精确数值。

|应用|基线及性质|A/real-app/ 下缺失文件与筛选条件|PDF x|未舍入 MEDIAN (ms)|显示 (ms)|
|---|---|---|---:|---:|---:|
|File-replicator|Cloudburst，文称部署|file-replicator/exec_latency.csv，ARGS 含 anna|391.9584|NA|33|
|File-replicator|Pocket，文称模拟|file-replicator/exec_latency.csv，ARGS 含 pocket|407.6692|NA|40|
|K-hop|Cloudburst，文称部署|k-hop/exec_latency.csv，ARGS 含 anna|496.6968|NA|78|
|K-hop|Pocket，文称模拟|k-hop/exec_latency.csv，ARGS 含 pocket|512.4075|NA|80|

- PDF SHA-256 分别为 `fd8e5c2f0eaefad079c4b390616c0e12164d9a1c5681fb9ed6797c88e397b834`、`5c5c5accb214ed06cf314fb3ad2939dcc7f93da2db9af711e26913db62bbd183`。运行 `revision/cloudlab.py` 可复查。原图 bar_width=0.15，5 根柱依次为 faaspe、anna、pocket、kayak、asfp。超过 4.5 时在同一高度 4.05 写入 `int(y_values.values[0])`，正数向下截断。未见单位换算或五轮聚合，外部表未筛冷热，原始 TIME_UNIT、样本量和版本均待补。P/evaluation.tex 将该子图缩到 0.64 倍正文宽度。
- 重画见 [双栏核查图](evidence/history/fig6a_audit.pdf) 和 [逐柱来源](evidence/history/fig6a_sources.csv)。7.16 英寸，外部仅列已确认的标签，未用整数充当柱高。缺完整六个应用的外部结果，Cloudburst、Pocket 的 76%、98–99% 等无法精算。Pocket 排除出主结果。
- 同平台数据来自 `faaspe/results/<app>-remote/<app>.csv`，按 hot 和策略取首行，List 另选 name=2。图中 FaaSPE 是按应用指定 local 或 remote。P 脚本默认根目录为 ~/Projects/faaspe/results，本次使用仓库副本，尚无环境清单能证明与原图逐字节一致。原 `compare` 会交换大小，掩盖负收益。以下统一按 100 × (1 − 图中代理延迟 / 各基线延迟) 重算，详见逐柱表。

|应用|图中 FaaSPE 取行|Kayak 降幅|ASFP 降幅|
|---|---|---:|---:|
|Auth|local|75.54%|75.90%|
|Calc-avg|local|60.09%|69.95%|
|User-follow|remote|12.44%|7.93%|
|File-replicator|remote|32.35%|30.20%|
|K-hop|remote|47.41%|7.67%|
|List-traversal|local|40.06%|58.94%|

这组结果只能说明历史固定侧和随机代理的差异。特别是 File-replicator 的 remote 样本没有完成复制。无法据此证明自适应算法收益。

### Fig. 4 单次 GET

`faaspe/functions/data-size/handler.py` 的 DataSize 初始化 1000 个键，cold 清一次，逐次取不同键，hot 由 PUT 填充。P/scripts/draw.py 的 draw_data_size 按 name、value_len 取首行，仓库 `results/data-size-remote/data-size.csv` 首行为 local。A/data_size/20250110-cold/exec_latency.csv（SHA-256 `ed22079333ba5bc966a49fcd283150d94597f88cf0247f701429b0ce9fb3e8c9`）按 ARGS 首字符数字取 cold，anna 取 hot，后缀 1:字节数:0，TIME_UNIT=ms，SAMPLE_SIZE=100，NUM_CLIENTS=100。后者字段含义需原执行器确认。FaaSPE 行 num_op=1000。未找到两侧原始请求、5 次重复和实际命中证明。图注称关 trigger，但 `scripts/batch/run_data_size.py` 未显式关，当前默认会影响 ≥100 KiB 的热读。原 yerr 传绝对 p99，使上沿变成 median+p99。

|字节|FaaSPE 热/冷中位 ms|Cloudburst 热/冷中位 ms|热相对冷降幅 FaaSPE / CB|FaaSPE 相对 CB 中位降幅 热/冷|p99 降幅 热/冷|
|---:|---|---|---|---|---|
|1024|0.19574 / 0.83244|0.47994 / 2.17438|76.49% / 77.93%|59.22% / 61.72%|66.54% / 86.03%|
|10240|0.23985 / 0.96738|0.53382 / 2.32708|75.21% / 77.06%|55.07% / 58.43%|96.61% / 86.68%|
|102400|0.73942 / 2.98131|0.64552 / 3.56233|75.20% / 81.88%|−14.55% / 16.31%|−35.38% / 67.75%|
|1048576|4.90713 / 23.94533|5.16522 / 17.77017|79.51% / 70.93%|5.00% / −34.75%|8.56% / 10.32%|

小对象 55–62% 及 p99 超过 66% 可由上述行支持。100 KiB 热读、1 MiB 冷读出现负收益，1 MiB Cloudburst 的冷热差也超出文称 75–82% 范围。禁止把单 GET 的中位数与另一次 PUT 的中位数相加解释整函数中位数。

## 二、实现核对（R3 主 3、次 1–3，R2 其他 3、4、6）

|入口|实现证据及差异|
|---|---|
|Python controller|faaspe/platform/function.py 的 create_function、write_arbiter_profile 仅从 lib/arbiter.py 的 DEFAULT_PROFILES 写 faaspe_rpn.json，缺配置会移除 manifest。invoke_function 用 Docker exec 启动一次 handler 进程跑一批请求，HTTP latency_seconds 包含整批。lib/benchmark.py 的 Benchmark.measure 只计 perform 的 time.time 差作请求时延，lib/bench_util.py 的 print_latency_stats 秒乘 1000 得 ms，日志乘 1e6 得 µs。|
|Algorithm 1|lib/ast_analyzer.py 的 iter_functions 用 ast.walk 找目标，Analyzer.generate_rpn 递归深度优先，先子表达式再附 + 或 *，与 P/design.tex 的 BFS 描述不符。get/put 贡献 1，无条件假设时累加两支，不展开递归。未知循环可能留下单次 body 和 unsupported 标记，不能将其当精确 AD。独立分析工具的结果未自动接入注册。|
|RPN / Arbiter|RPNExpression.evaluate 栈求值，Arbiter._explain 在缺 profile、RPNError、强制未知时返回 unsupported_static_analysis，AD=None，默认 func。无 K-hop 名称专用分支，File-replicator、User-follow 同样缺默认 profile。支持时以默认大小比较 Φcache 与 Tfunc+load，平局 native。独立阈值环境变量即使被读取也未参与此比较。|
|J-KV|jkv/proto/jkv.proto、src/client/kv_client.cpp、src/cache/cache.cpp 的 Start、ProcessUserRequest、ProcessKVResponse 及 src/communication/zmq_server.cpp 的 HandleRequest、ProcessGet/Put/Func。PUSH/PULL，命中直接返回，未命中转存储并填充。PUT 先缓存后等回复，LWW 缓存将存储端失败也回为 true。src/store/kvstore.cpp 的 put 要求版本严格增长。cache.h 为 unordered_map，未找到文称 LRU。|
|Trigger|CacheServer::MaybeDispatchObjectSizeTrigger 仅在 LWW 热 GET 路径触发，miss 回填不查阈值。src/util/config.hpp 默认开，≥102400 字节，FUNC NONE，参数 {key}。与正文 “exceeds” 和 128 KB 配置有差异，符合决策表 ≥。lib/jkv_client.py 收到 FUNC 回空值及成功标志。旧逻辑无通用首写和外部副作用保护，不能推定整函数已执行。|
|队列、隔离|ZMQServer::Start 串行接收，默认 config/config.example none 即 L0 同步内联，InlineRunner 不执行超时。其他模式每 FUNC 一个 detached thread。src/store/function_runner.cpp 的 L1 按 client_id 和函数名复用管道进程，ExternalFuncWorker::invoke 互斥，L2 每次新进程。JKV_L1_WORKER_CMD 默认 ./build/jkv_func_worker，scripts/run_func_worker_container.sh 为可选容器。未找到默认暖容器、独立有界 FUNC 队列或精确排队时间。|
|心跳|lib/storage_heartbeat.py 的 StorageHeartbeatMonitor 通过 JKVClient.heartbeat、缓存 PING 转发及 ZMQServer::ProcessPing 采样 RTT，减历史最小值后截零。默认关，间隔 500 ms，客户端锁会串行化。scripts/run_dynamic_storage_load_direct.py 每 5 请求手动采样，0/2000 µs 为注入。functions/dynamic-storage-load/handler.py 负载非零时用 EMULATE 替代 GET，未模拟真实排队。|
|一致性、故障|OCC 为 Optimistic Concurrency Control。src/cache/occ_cache.cpp 管读写集，src/store/occkvs.cpp 的 validate 在同一互斥区验证并提交。BEGIN_TX 无应答，协议没有独立 COMMIT。未找到跨分片事务、主备同步、选主、恢复或故障注入证据。默认单地址内存 LWW，不能据此验证 P/design.tex 的 primary-backup。|
|外部基线|仓库、同级 faaspe-original 与 A 未找到 Cloudburst 部署器或 Pocket 模型代码。A 仅五个 CSV，包括 cache_cold/0731-pocketfix，缺 Fig. 6a 数据。P/evaluation.tex 仅称 AWS 部署不兼容，模拟访问延迟。作者已确认引用 Pocket-DRAM，原文数据见下文。仍需原启动命令、AWS 服务依赖和无法在 CloudLab 部署的具体原因。|
|Kayak / ASFP|bench_util.strategy_placement 分别为各半随机 native/func 和 20% pushback、80% func。lib/kayak.py 有 KayakLoop 但该入口没有调用。pushback 常为先 FUNC NONE 再本地操作。不能标为原系统完整调度。|
|原脚本|faaspe/scripts/param_parser.py 的 read_nodes 和 runner.py 的 remote_run 仅使用前两台，网络地址另取 remote_servers。batch/run_app.py、run_list_traversal.py、run_data_size.py 是原批次，单次 1000，未见 100 次预热。revision_experiments.py 的 run_worker 分别启动预热和正式进程，策略历史不继承。cloudlab_revision_full.py 默认 5×(200+3000)。direct 系列通常 300 次，校准预热不能当策略预热。|

### 工作负载语义

- `faaspe/functions/file-replicator/handler.py` 的 init_kvs 把 1,048,576 随机字节编码为 1,398,104 个 Base64 字节。perform 原 native 未触发才将 source 实际取回并 PUT target，热 GET 在缓存结束，写会转发。func 只调用 NONE，触发分支提前返回，均不复制。版本从 i=0 递增。代码无法支持把远端成功等同于写回。
- `functions/k-hop/handler.py` 以 facebook_combined.txt 第一列为键，88,234 行，3,663 个源键，未双向化或去重。K=1 只读起点邻接表，K=2 再读有出边的每个相邻点。run_app.py 不传 K，handler 默认 2，旧 CSV 第一列为 2，当前 handler 另记 k，原执行版本不确定。原 func 仅 GET 起点，K=2 未遍历。Random 的 khop_trace.csv 共 100 行，K=1/2 为 65/35，循环三次。Stable 的 300 行前后各 150。
- `functions/list-traversal/handler.py` 的 depth 从 DEPTH 读取，没有可直接省略的默认值。图 6a 属 data-intensive，正文和浅访问按 1，绘图硬选 2，batch 扫 1/2/4/8。实际是 1000 个数字键首尾相接，不读取社交图。native 依赖上一步返回值，func 只读起点，虽有内建 TRAVERSE 但未调用。User-follow 的 remote UPDATE 写入 i，native 追加字符串，图取 remote 与正文 compute 也不符。
- `functions/placement-{matrix,trace}/handler.py` 的深度为同键反复 GET，旧 remote 只 GET 一次。旧缓存触发 NONE 后循环可继续，不能当作执行了完整函数。只有单分片、无需外部副作用且能证明执行等价的工作负载进入 T1。

## 三、状态、分母与 Oracle（R1、R3 主 3）

`faaspe/lib/profiler.py` 的 Profiler.choose → _choose → record → _finish_explore_if_ready。状态按**进程内 function_name**共享，不按 K、深度或输入桶划分。如下为旧实现。

|条件|当前调用|后续|
|---|---|---|
|未知 RPN，裸默认|Arbiter 返回 func，默认 explore_on_unknown=False，R=0|可无限继续 storage，也能因正常样本超限而启动探索|
|未知且开启探索，尚无 override|choose 当场 _start_explore，首样本 native|交替 native、func，按最终侧累计，改道可能延长探索|
|普通可估样本|record 按最终侧重算，native miss 借用 storage 估计，hit 用最大对象桶，func 用基准加负载|严格 actual > γ × expected + δ，最近 W 个可评估普通样本中 ≥V 即启动，不必等满 W。触发样本仍是普通调用，窗口清空|
|探索中|无窗口更新，每侧至少 E=10|比较中位，平局 native，安装 override，fallback_count 此时才加一|
|override 中|reason=fallback，fallback_invocations 加一，不更新窗口|支持静态分析的函数不会周期重验|
|未知且 override 已存在、R>0、总调用序号为 R 的倍数|从 1 开始的 invocations 在 choose 先加一。recheck_count 加一，立即取探索首样本，reason=explore|仍需完整两侧 E。分母包含首次探索和预热，不从安装时起算|

`placement_variants.json` 的 faaspe 打开未知探索，`scripts/run_khop_trace_direct.py` 另设 R=100，runtime-only 强制未知。默认算法没有“只首次走 storage”的保证。新 `revalidated` 单独命名，首次未知探索先取 storage，每实际使用 100 次 override 后下一次重验，支持 AD 时也适用。旧路径不变。旧测试 test_profiler_recheck_allowed_when_static_profile_missing 误断言 reason=recheck，已改为检查实际 explore、状态和计数。

**分母审计。** P/evaluation.tex 的 Table V 是手写值，未找到自动生成分母的脚本。[历史汇总](evidence/history/table_v_audit.csv) 按 P/scripts/draw_revision_eval.py 的 TRACE_EXPERIMENTS 读取各自 *_oracle_metrics.csv。按完成轮数除以 num_op 重算如下，未以完成轮数推定启动数。

|旧 FaaSPE，N=300|Table V|完成/N|探索样本、override 的独立证据|
|---|---:|---:|---|
|Dynamic Input|0.3%|1/300 = 0.333%|缺 mixed 逐条日志|
|Dynamic Load|0%|0/300|invocation_log_summary.txt 显示普通 300，探索和 override 各 0|
|K-hop Random|1%|1/300 = 0.333%|同目录摘要为 20/300 = 6.667%，280/300 = 93.333%，与当前 R=100 逻辑不一致|
|K-hop Stable|1%|3/300 = 1%|缺逐条，且该行 oracle_total_time_s=0.262556，oracle 本行 total_time_s=0.230578，不能认定同批|

Profiler-Only 四个完成计数均为 3。旧 `Benchmark.log_invocation` 把探索和 override 都记为 fallback_triggered，`scripts/summarize_revision_results.py:fallback_frequency` 对该布尔值取均值，Random 算出 100%。旧字段还可能把 trigger_check_us 非零当作触发。当前 E=10、R=100 且无改道时，300 次未知分析请求会在 1、100、200、300 启动，4 次启动、3 次完成、61 个探索样本、239 个 override、3 次重验证。最后一轮只采了一个样本。此为状态机测试预期，不能替代旧日志。

**Oracle 口径。**

- Fig. 8 的 P/scripts/draw_revision_eval.py 以 normalized_regret 作 NPL。静态目录为 placement-matrix-depth-sweep-size1k-20260620、placement-matrix-size-sweep-depth1-paper-sizes-invlog-20260621。run_placement_matrix_direct.py:add_oracle_metrics 按 (depth,size) 比两侧中位数，平局 local。正确率按侧计数。run_list_traversal_placement_accuracy.py:summarize_case 则把多数侧算单个 0/1。summarize_revision_results.py 以 case、rep 固定侧中位数判定并逐条算命中率。
- Dynamic Input、Load、K-hop 的 run_*_direct.py 使用 bench_util.strategy_placement 的规则 Oracle。分别为 size≤1024 且 depth∈{1,2} 走 compute，depth=8 且 load≤0 走 storage，K=1 走 compute。未发现按论文所述对每种参数实测两侧后生成规则的过程。旧 trace 汇总按行号截取较短长度，同侧收 Oracle 时延，异侧收 max(本次实际, Oracle)，再除 Oracle 时延和。Oracle 时延无效会跳过但 accuracy 分母仍为截取长度。normalized_total_latency 又是整轮耗时比。Dynamic Input 的 0.92333 与 1.09772 对应约 92.33% 和 1.10，原文 1.09 非常规四舍五入。
- 新 report.py 仅离线按同一 case、rep、序号、键及输入配对，强制两侧各一次，按最终侧查表，NPL = ΣLᵢ(pᵢ)/Σmin(Cᵢ,Sᵢ)，平局任一侧正确，零分母留空，配对缺失报错。测试 C=[1,5]、S=[3,2]、选择 storage/compute 得 8/3。该参考对噪声敏感，不是逐请求真实最优标签，也未把重定向及探索的全部实际代价计入查表损失。真实时延另列。T3 的多次同输入校准不在本轮。

## 四、T1 运行记录（R1，R2 其他 1、5、6）

### 范围与证据

正式批次 `t01-ecaa5183ba3f`。CloudLab pc730（计算、cache、独立请求进程）和 pc738（J-KV），两台均为 Xeon E5-2630 v3，32 逻辑 CPU。使用实验网 10.10.1.1/2，端口 54101–54104，Ubuntu 22.04。按项目 direct 模式复用 Python 库，主机 venv 运行，未走 Docker/HTTP。P/evaluation.tex 要求一台平台、六台存储和额外请求机，当前两节点、单分片结果仅用于修订验证。未重新校准既有延迟曲线。未固定 CPU 亲和性。没有注入负载。每组重启缓存、请求进程并创建独立前缀，存储和控制器进程在一批内复用，不等同于重启整套集群。

- [归档](evidence/t01-ecaa5183ba3f.tar.gz) SHA-256 `3cef9b31436d1283979f237cd1daa1f615904212b3a8c6c95a8052c5c8a0946d`。含 output/ 下 JSONL、cache 日志、tracked.diff、CSV、配置、绘图、测试。另存 [数据和代码哈希](evidence/source.json)、[实际配置](evidence/manifest.json)、[客户端](evidence/client.txt) 和 [存储端](evidence/storage.txt) 主机信息。归档完成后增加独立 verify.py，在远端对同批文件复核，后续编排自动调用。
- [测试](evidence/tests.txt) 26 项通过。完整回放 79 组，68,833 次含预热，正式 62,829 次，57,833 条唯一请求日志含预热，另 11,000 次 nolog。阈值 131071、131072、131073 字节的触发结果分别为否、是、是。所有强制侧均无改道。检查了时延单位、零分母、W/V、E/R、未知 AD、重验、写后及外部副作用屏障、阈值、AST、访问次数、快照与应用布尔输出。未发生回放超时或请求错误。
- `revision/paper.json` 固定 1 KiB=1024 B，默认 1024 B，Dlinear=4，Strigger=131072 B，γ=1.5，δ=200 µs，W=10，V=5，E=每侧 10，R=100。lib/placement_latency_model.json 的首桶 1024，深度 <4 且对象 ≤10240 B 时优先查小深度表，深度 4 起使用线性模型。Arbiter 的 object_size_threshold 并非 C++ 缓存开关。使用仓库模型而非跨节点移植校准结论。
- 静态点选择深度 1、1024 B。Dynamic Input 使用 placement-trace/depth_size_trace.csv 的 300 行，深度 1/2/8 分别 97/98/105 次，1 MiB 共 77 次。每阶段从头循环，测量跨三轮再加 100 行。每点每策略 5 轮，100 预热加 1000 测量，闭环 1，轮换并反转策略顺序。种子 841 仅用于构造确定性复制数据，固定 trace 不重新抽样。固定侧 local、remote 禁用 trigger。faaspe 使用旧 Profiler 配合显式未知探索及 R=100，cold 仅替换 Profiler，保留数据、缓存、进程和心跳，nolog 仅关闭逐条日志。revalidated 为单列实验修订。
- 数据在新键空间里初始化，PUT 填热。只有带显式 safe 标记的首个无副作用 GET 可改道，PUT 或 side_effect() 撤销资格，触发后即返回。C++ 专用构建只对 T1 内建执行等价重复读、复制和图访问，限 L0、LWW、单分片及 1:t01- 前缀。复制每次仅提交一次，检查 target 最终内容与版本。没有将任意用户函数或跨片写纳入回放。图和重复读的对外返回值只有成功标记，此外核对实际访问次数和清缓存后的所有数据，不能据此声称验证了完整业务返回体。

### 实测结果

[每轮计数、p50/p95/p99](evidence/runs.csv) · [逐轮配对](evidence/paired.csv) · [跨轮汇总](evidence/summary.csv) · [日志开销](evidence/logging.csv)。下表为各轮指标的中位数，括号为 IQR。accuracy 和 NPL 使用同轮独立两侧回放。

|场景|策略|executor p50 µs (IQR)|请求进程 p50 µs|配对 NPL|accuracy|
|---|---|---:|---:|---:|---:|
|静态|local|409.11 (5.70)|631.99|1.0002|99.9%|
|静态|remote|1014.53 (73.92)|1274.53|2.5794|0.1%|
|静态|faaspe|446.13 (21.88)|790.53|1.0130|99.0%|
|静态|cold|452.47 (3.63)|799.02|1.0138|98.9%|
|静态|revalidated|453.23 (21.74)|800.40|1.0867|93.9%|
|Dynamic Input|local|1455.20 (476.91)|1660.02|11.7496|47.1%|
|Dynamic Input|remote|1006.51 (48.16)|1282.98|1.2452|52.9%|
|Dynamic Input|faaspe|1099.94 (35.09)|1468.77|1.1992|72.8%|
|Dynamic Input|cold|1051.13 (51.02)|1428.67|1.1506|74.0%|
|Dynamic Input|revalidated|1064.57 (53.21)|1453.38|1.2232|62.5%|

**预热确实会训练策略。** Dynamic Input 的 faaspe 五轮每轮测量 0 次启动、1000 次 override、257 次 trigger。第一次测量 policy_index=101。cold 从 1 开始，五轮各启动一次。禁止仅凭 0 次启动声称回退影响可忽略。revalidated 在此处的配对 NPL 和命中率均未优于 faaspe。动态场景 remote 的实测 p50 低于 faaspe。测量循环含缓冲、不含最终刷盘，五轮同轮 buffered−off 的每请求墙钟差中位数，静态 +53.19 µs，动态 +103.79 µs。两组都保留元数据和 RPC 计量，差值包含反馈路径变化及系统波动。

### T0 补充验证

以下各一轮，仅作语义核查，不能替换历史图表。

- 复制每策略 1 次预热、5 次测量。实际各 1 GET、1 PUT，逻辑读写合计 2,796,208 B。首个测量样本，local 两轮串行往返，客户端向 cache 发送/接收 protobuf 1,398,164 / 1,398,191 B，remote 一轮为 33 / 46 B，触发样本一轮为 35 / 46 B。原代理 NONE 的低延迟没有验证这种等价性。复制的 native 全部可能被重定向，按最终侧采样的探索可能长期无法凑满两侧 E。
- K=1 固定 100 次，使用原邻接表，100% 为 1 GET。Random、Stable 各 300 次，双侧预先删去没有出边的邻居，符合原递归的可访问节点集合，改变了编码长度及成员查找成本。Random 中 K=1 的 195 次、Stable 中 K=1 的 150 次也全为一次。K=2 的 GET 分布按 次数×频数 列出，Random 为 1×18、2×42、3×3、4×6、6×6、8×6、9×3、10×6、11×3、15×3、22×6、24×3。Stable 为 1×22、2×60、3×4、4×10、5×5、6×5、7×4、8×7、9×4、10×6、11×3、12×1、15×3、16×2、17×2、21×1、22×7、24×2、25×1、37×1。
- 两条混合 K trace 均观测到旧策略首样本 compute、4 次启动、3 次完成、探索 61/300 (20.33%)、override 239/300 (79.67%)、3 次重验。revalidated 首样本 storage、3 次启动、3 次完成、60/300 (20%)、240/300 (80%)、2 次重验。未知 AD 一直是 null。

### 日志读法及边界

`revision/observe.py` 扩展 JKVClient、Profiler，复用 InvocationLogger。request_id 全局唯一，阶段内 trace_index 从 0 开始，source_index 指回原 trace。input_key 与 input_bucket 共同标识输入。initial_side 是 Profiler 后、trigger 前，selected_side 是最终侧，reason 保留 Arbiter 原因，结合 fallback_phase、exploration_start、override_after、trigger_used 阅读。两侧估计保留 Arbiter 原始可见值，未知和未评估处为 null。posthoc_expected_us 与 expected_side 对应最终执行侧，violation 作为单次诊断，是否计入窗口看 window_updated。窗口达到 V 时保留清空前计数。固定侧跳过策略，没有窗口。storage_heartbeat_* 为按约 500 ms 在请求间主动采样的快照。

actual_execution_latency_us 只含 execute，controller_us 从客户端元数据初始化到反馈完成。client_e2e_us 是同一台节点上独立请求进程通过 Pipe 发出输入至收到回复，包含进程通信，不能替代额外机器的网络 E2E。各段均由同进程单调时钟计算。get_count/put_count 是客户端请求，actual_gets/puts 剔除被拦截的 GET 并加入 storage_gets/puts。request_bytes/response_bytes 为 Python 与 cache 之间实际 protobuf 消息大小，不含 ZeroMQ/TCP 头和第二跳。rpc_ns 含序列化和等待，storage_service_ns 是其中嵌套的存储函数时间，executor_other_us 为逐请求残差。无法准确分离纯计算和排队，pure_compute_us、queue_us 留空。错误和超时中止并尽量保留已缓冲日志，不重试写。尚缺逐跳网卡计数及端到端业务输出。

## 五、复现

仓库根目录 PowerShell。第一行仅静态解析，不执行本地测试、构建或基准。其余命令通过 SSH 远程构建并运行，按需选一个。现有两节点及 Python venv 已准备好。

```powershell
.\.venv\Scripts\python -B revision\cloudlab.py
.\.venv\Scripts\python -B revision\cloudlab.py --run smoke
.\.venv\Scripts\python -B revision\cloudlab.py --run audit
.\.venv\Scripts\python -B revision\cloudlab.py --run full
```

- 复用 scripts/param_parser.py:read_nodes 和 faaspe/nodes.txt，需本机 venv 中有 libconf、可非交互 SSH，使用默认实验网，勿并行占用同一端口。smoke 含边界和两点短回放，audit 含边界、复制和三条图访问，full 含全部和两点五轮。每次新建 ~/projects/t01-随机串 和 revision/runs/同名目录，读取本次输出后停止自有进程。默认 J-KV 构建不定义 FAASPE_T1。已在两台节点独立 build-vanilla 目录验证不启用宏时 Release 的 cache_server 和 jkv_server 编译通过。setup.sh 只在上传副本应用原 CloudLab CMake 兼容修改。
- 新 Ubuntu 22.04 节点依赖如下。第一组在两节点，第二组仅计算节点，首次准备时执行。

```bash
sudo apt-get update
sudo apt-get install -y build-essential cmake protobuf-compiler libprotobuf-dev libzmq3-dev libspdlog-dev libfmt-dev libconfig++-dev python3-venv python3-zmq python3-numpy python3-matplotlib
python3 -m venv --system-site-packages ~/t01-env
~/t01-env/bin/pip install protobuf==5.28.1 pytest==7.4.4
```

在计算节点的完整项目目录复核或重画。外部 CSV 齐备时 historical.py 可加 --archive 指向含 real-app 的目录，会检查单位及整数标注。各次重画用新输出目录。下列 verify.py 需用交付版脚本，原实测目录在它加入之前上传，本次通过 SSH 标准输入执行了该检查。

```bash
~/t01-env/bin/python -m pytest -q faaspe/tests/test_profiling_meta.py revision/test_t01.py
~/t01-env/bin/python revision/historical.py history-new
~/t01-env/bin/python revision/verify.py output
```

**仍需补齐** 外部基线全量 real-app CSV 和 Pocket 模型，旧运行的策略环境、热身边界、逐请求日志与同批 Oracle，原稿拓扑、容器及复制/故障实证。上述历史引用、两机实测、状态机测试三类证据应分别使用。

## T2 / T3 补充核对

仓库内 `docs/paper.pdf` 与上述 P/paper.pdf 的 SHA-256 相同。按 `docs/TCC-DecisionLetter.txt` 中 R1.3、R1.4、R2 存算分离对照及 R3 K-hop 问题，增加了相同 J-KV 上的策略对照、误差分析及低频函数回放。参见 [T2/T3 的命令、结果及解释范围](T2-T3.md)。T4/T5 不在本批范围内。

作者确认 Pocket 数据取自 `docs/Klimovic 等 - Pocket Elastic Ephemeral Storage for Serverless A.pdf`（SHA-256 `a1a968187ec26bef99f0490b9d5cce1d9982fe746e4ebb9affee603376d5793e`）。Klimovic 等，OSDI 2018，印刷页 436 Fig. 5 在 AWS Lambda 无负载 1 KB 对象条件下，Pocket-DRAM 的 PUT 标注 437 μs、GET 标注 317 μs。Fig. 6 的 1 MB 数据是 100 个 Lambda 的聚合吞吐量。单次 1 MB 复制的 GET、PUT 延迟无法由该吞吐量直接推出。仍未找到原模拟器对各大小和操作的取值、单位转换、注入位置、是否叠加实际 I/O、并发和排队处理。因此保留引用出处，不能把 Fig. 5 的单次访问读数当成 FaaSPE Fig. 6a 的函数延迟，也未用其补齐旧基线。
