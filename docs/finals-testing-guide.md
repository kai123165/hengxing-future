# 决赛技术验证：自己动手运行与结果解读

以下命令在项目根目录的 Git Bash 中执行。PowerShell 使用 `.\.venv\Scripts\python.exe` 作为 Python 入口。

回退包位于 `D:\作业\赛题一-疯狂星期四-衡行未来\衡行未来_决赛开工前回退_2026-11-28_103216.zip`，不要在未备份当前实验产物前直接覆盖项目。

## 1. 先跑快速验证（不调用真实模型，不花钱）

```bash
.venv/Scripts/python.exe -m pytest backend/tests/test_platform.py -q
.venv/Scripts/python.exe scripts/replay-final-rail.py
.venv/Scripts/python.exe scripts/benchmark-scheduling.py --samples 4 --concurrencies 1 4 --fault-rates 0 0.2 --warmup 1 --retry-delay 0 --latency-scale 0.05 --output-dir artifacts/finals/quick-check
```

预期：

- 第一行检查平台调度与恢复回归，实际通过数以终端输出为准；
- 第二行显示 `external_calls: 0`、`solver_status: FEASIBLE`、回放后 `failures: {}`；回放使用确定性搜索预算，重复运行应得到同一文件；
- 第三行输出结果目录位置、样本数和 10 个场景的验收结果。快速档只检查流程，不作为决赛性能结论。

### 1.1 规划验收证据（2026-12-01 新增）

决赛要求的“规划稳定性”单独固化为一条可复现命令，不调用真实模型或外部工具：

```bash
.venv/Scripts/python.exe scripts/verify-planning-acceptance.py --full-suite
```

预期：

- `claims: "11/11"`：全国省级目的地自动推荐、偏好驱动内容目标、同名地点消歧、未解析地点不伪造接驳、矩阵预算内保住主链、限流退避重试、格式失败可诊断/可回退、内容不足与写入失败的降级交付、模糊表达确定性归一、重复失败自动冻结与守卫式启用、本地知识检索进入规划证据链；
- `replay_passed: true`：主案例回放两次运行输出逐字节一致，`external_calls: 0`，复核失败项为空；
- `full_suite_passed: true`：全量后端回归通过（本轮 519 项）。

输出 `artifacts/finals/planning-acceptance.json`（含提交、工作区状态、逐条用例耗时和回放哈希）与 `planning-acceptance.md`（答辩可直接引用）。去掉 `--full-suite` 可只跑规划验收，约 30 秒。

意图自适应的量化口径单独保存在 `artifacts/finals/intent-adaptation.json` 与同名 `.md`，由 `scripts/evaluate-intent-adaptation.py` 生成：24 条标注输入、脚本化 Router、关闭/启用适配两臂对照，`external_calls: 0`；它衡量确定性适配层，不衡量云端 Router 的识别率。自动进化的触发、留出不足时阻断、守卫式启用与拒绝路径由 `backend/tests/test_evolution_auto.py` 覆盖，真实启用仍只在后台评测通过后发生。

## 2. 跑全量回归

```bash
.venv/Scripts/python.exe -m pytest backend/tests -q
npm.cmd run build
```

后端检查功能、权限、暂停、取消、重试、SQLite 并发事务和调度约束。前端构建完成后，用 `npm.cmd run test:driving` 验证已启动的本地工作台，覆盖修改目的地和自驾路书交互。

### 版本标注提醒

2026-12-01 的规划修复（矩阵端点先行解析、主链保留、限流退避、接驳站名）晚于现有压力矩阵。引用 `artifacts/finals/*benchmark*` 时必须同时标注其生成日期与代码版本；规划类结论引用 `planning-acceptance.md`，不要与调度压测混用口径。

## 3. 跑正式压力矩阵

当前决赛版本的压力对照可以用 1、2、4 个并发会话重跑，使用模拟执行器的原始执行延迟和生产一致的重试等待：

```bash
.venv/Scripts/python.exe scripts/benchmark-scheduling.py --samples 20 --concurrencies 1 2 4 --fault-rates 0 0.2 --warmup 2 --output-dir artifacts/finals/current-benchmark
```

此前 1800 会话的矩阵按下方参数运行。复跑时请使用独立目录，便于区分版本和原始数据。

```bash
.venv/Scripts/python.exe scripts/benchmark-scheduling.py --samples 30 --concurrencies 1 2 4 8 16 --fault-rates 0 0.05 0.2 --warmup 3 --output-dir artifacts/finals/wide-rerun
```

这是本地模拟执行器。每个模式、随机故障率与并发数的组合共享一个调度器和 Agent 池，同批会话竞争同一个队列。随机故障使用 `SHA-256(seed, session, task, attempt)`，其中 `session` 由故障率和样本序号决定。引用结果时标明样本规模、预热和故障设置。完整矩阵与三档矩阵均使用原始固定延迟和生产一致的 1 秒重试等待。快速档用于检查流程。

输出：

| 文件 | 你怎么看 |
| --- | --- |
| `stress/benchmark.csv` | 每个会话一行原始数据，可用 Excel 打开；不要只看平均值 |
| `stress/benchmark-summary.json` | 完整配置、seed、原始样本和汇总，适合存档与复核 |
| `stress/benchmark-summary.md` | 先看这个：对比静态/动态、通过项、失败项和局限 |
| `stress/stress-scenarios.json` | 暂停、恢复、取消、重试、失败切换和 Agent/工具权限边界场景结果 |
| `artifacts/finals/fairness-stress.json` | 单槽位强制争用下的首次服务位置、最大竞争连续执行数和公平让出次数 |

重点指标：

- **成功率**：最终完成任务的会话比例。故障后能重试成功也算成功，但必须同时看失败/重试次数。
- **平均/P50/P95/P99 秒**：会话耗时及尾部延迟。P99 不是“99%用户都低于它”的精确承诺，小样本下只作描述。
- **成功任务/秒**：只统计真正成功完成的任务，失败任务不计入吞吐；越高说明单位时间有效完成越多。
- **最大排队秒**：最慢任务等了多久，用于发现个别会话被饿死。
- **容量违规**：实际并发超过全局、单运行或单 Agent 上限的次数，必须为 0。
- **Slot 泄漏**：任务结束后容量没有归还，必须为 0。
- **死锁/超时**：任务无法继续推进，必须为 0。
- **故障恢复率**：注入失败后最终恢复的比例，不能把“没有故障”算成恢复成功。
- **公平让出次数**：动态调度为避免同一会话连续占用而让出队首的次数；来自决策事件，不是人工填写。
- **最大连续执行数**：一个会话连续执行任务的最大数量，用来检查公平规则是否实际触发；没有其他可执行会话时可能超过上限，不能单凭这个数判断饥饿。

通过标准包括容量违规、死锁、超时、槽位泄漏和非预期会话异常均为 0，0% **随机故障**组全部成功，暂停、恢复、取消、重试和切换场景通过。多 Agent 模式在 0% 随机故障组仍注入指定交通执行者的首试失败。单执行者和多执行者模式在容量、候选配置和固定故障上有差异。比较调度策略时以使用相同执行池的静态和动态组为准。禁用 Agent、越权工具及混合配置分别检查。

### 此前 1800 会话结果怎么读

- 总成功：`1742/1800`，`96.78%`；0% 随机故障 `600/600`，5% `600/600`，20% `542/600`。
- 20% 故障恢复：`422/545`，`77.43%`；仍有 58 个会话在有限重试后终态失败，必须如实报告。
- 最大分组 P99：`8.1128s`；最大排队：`2.157s`。
- 硬安全项全部为 0，10/10 场景通过，总判定为通过。
- 20% 故障时动态多 Agent 更好：成功率 `91.33% vs 83.33%`，恢复率 `79.23% vs 68.00%`，合并 P95 `2.6736s vs 2.7369s`。
- 0% 随机故障时动态有效吞吐更高，但高并发 P95 不全面领先；不要宣称“所有情况都更快”。

混合长短 DAG 矩阵没有制造持续同会话争用，所以矩阵中的公平让出为 0 是正常现象，不能据此说公平无效。单独运行强制争用用例：

```bash
.venv/Scripts/python.exe -m pytest backend/tests/test_platform.py::test_cross_run_fairness_stress_prevents_starvation_under_contention -q
```

该用例让 8 个会话竞争 1 个槽位，共 96 个任务；记录显示所有会话最晚在第 21 个任务首次获得服务，有竞争时最大连续执行数为 2，产生 22 次公平让出，结束后槽位全部归还。对应存档为 `artifacts/finals/fairness-stress.json`。

## 4. 真实环境烟雾测试（会消耗极少额度）

先检查，不调用外部服务：

```bash
.venv/Scripts/python.exe -c "import os; from dotenv import load_dotenv; load_dotenv('.env'); print({k:bool(os.getenv(k)) for k in ['MODEL_BASE_URL','MODEL_NAME','MODEL_API_KEY','AMAP_API_KEY']})"
```

四项应为 `True`。明确允许真实调用后才执行：

```bash
.venv/Scripts/python.exe scripts/smoke-live.py --live
```

如果本机出现 `Invalid port: ':1]'`，这是代理环境变量问题，不是模型故障。可仅对本次进程绕过代理：

```bash
.venv/Scripts/python.exe scripts/smoke-live.py --live --ignore-env-proxy
```

它只做一次最多 32 Token 的模型回复和一次高德 `maps_geo` 只读查询，不订票、不下单、不写业务数据。输出 `artifacts/finals/live-smoke.json`：

- `model.status: passed`：真实模型链路可用；
- `amap.status: passed`：真实 MCP 连接和只读工具可用；
- `external_calls_attempted: true`：这是真实调用，不是回放或模拟；
- `passed: true`：表示没有失败项；只有 `model.status` 和 `amap.status` 都是 `passed` 才能称两项真实链路均通过，`skipped` 只表示未配置，不是通过。

该测试只证明链路连通，不代表完整路书已经通过真实资源核验。

## 5. 怎么查看“为什么调度器选了它”

在运行详情或事件日志中搜索 `scheduler.task_decision`：

- `selected_agent_id`：实际选中的 Agent；
- `candidate_scores`：所有候选的分数、负载、近期成功率、错误率、平均延迟和画像样本数；
- `wait_seconds`：任务在共享队列等了多久；
- `fairness_yielded_by`：如果本次是为公平而插入，记录哪个会话让出了队首；
- `cooldown_bypassed`：是否因为所有候选都在冷却而不得不继续执行；
- `reason`：本次选择采用的调度规则。

再搜索 `scheduler.dag_analyzed`，可以看到每个任务的 `critical_path_seconds`、`duration_source`、`downstream_count` 和 `urgency`。这些字段比一句“使用了智能调度”更适合答辩时展示。

## 6. 算法升级前后，行为有什么不同

| 场景 | 升级前 | 升级后 |
| --- | --- | --- |
| 两条任务链长度相同但耗时不同 | 可能把短链当关键链 | 按估算秒数识别真正更长的链路 |
| 一个会话持续提交高优先级任务 | 可能长时间占用共享执行器 | 连续执行达到上限后让最久未服务的可执行会话先执行 |
| 低优先级任务一直排队 | 可能被新任务持续压后 | 等待越久优先级越高，但提升有上限 |
| 某 Agent 连续失败 | 空闲时仍可能被反复选中 | 达到阈值进入冷却，优先选健康候选 |
| 所有 Agent 都在冷却 | 容易卡死 | 允许尽力执行并记录冷却绕过 |
| 后端重启 | 画像清空 | 从 SQLite 恢复最近表现 |
| 你问“为什么选它” | 只能看到结果 | 事件中有候选评分、画像、等待、公平惩罚和原因 |

## 7. 哪些结论不能说

- 模拟基准的秒数不是真实模型/MCP 延迟。
- 一次真实烟雾测试通过，不等于所有真实车次、房价、天气和路线都可用。
- 离线回放使用保存快照和合成接驳路线，不等于现场执行。
- P95/P99 需要足够样本；30 个样本仍不足以保证稳定统计结论。
- 压力测试证明调度约束和恢复行为，不证明真实多用户部署已完成。
