# NoF VSegment 项目优化点整理

- 日期：2026-12-07
- 来源：第二阶段至第六阶段的任务书、回执与报告（`HANDOVER.md`、`工作汇总.md`、`接手以来重要结果.md`、各阶段 README）
- 目标：把“怎么做的、改了什么代码/环境、打了什么补丁、达到什么效果”整理成一份可追溯文档
- 结论：**代码只提交了客户端完成等待优化（PR #2，Mooncake，+101/−9）**；其余主要是环境/拓扑/配置优化和实验，SPDK 基础改动属于独立任务。

---

## 0. 一句话总结

NoF VSegment 从“单 target 比 plain 慢约 2.03×”做到“双 target 下 P50/Avg/P90 达到 parity”：

- 核心优化是 **双 target（member_count=2）**，把两个 child 分摊到 node3/node4；
- 写入侧靠 **etcd 64MiB + 一整块 256GiB/member extent** 解决 60k 写入墙；
- 传输侧确认 **capsule 必须 URMA**；
- 客户端侧做了 **完成等待 v2.2**，省 6.49µs，已提 PR #2；
- P99 仍是 1.371×，未解决；独立 SSD 方向性 −14.4%，未提交。

---

## 1. 目标与正式口径

| 项 | 内容 |
|---|---|
| 原目标 | 单 key（4–8MiB）读时延 750µs → 300µs |
| 用户硬约束 | 开 vsegment 不能比 plain 慢；验收 parity：vseg P50 ≤ plain × 1.05 |
| 正式口径 | 60,000 keys × 4MiB；T1（threads=1/batch=1）；warmup=128；qpairs=4；verify=false；DIAG 关；顺序读；每臂 ≥6 轮，V3→P3→V3→P3 交替 |
| 聚合 | Avg=各轮均值；P50/P90/P99=各轮同分位中位；不报吞吐；spread>3% 标原因、>10% 不进表 |
| 拓扑 | reader node2；master+etcd node4；target A node3 + target B node4；plain 只用 node4 |
| vsegment | member_count=2；stripe=2MiB；extent=256GiB/member（逻辑 512GiB）；required_medium=nof；partitions=1 |

### 1.1 三个关键配置层次

| 层次 | targets | PSegments | vsegment 数 | member_count | stripe | extent / 数据 | 用途 |
|---|---|---:|---:|---:|---|---|---|
| 单 target 基线 | 1（node4 B） | 1 | 1 | 1 | 2MiB/4MiB（历史） | 早期 400-key 口径 | 早期 2.03× 对照 |
| 双 target RAID 正式 | 2（node3 A + node4 B） | 2（1/target） | 1 | 2 | 2MiB | 256GiB/member，逻辑 512GiB，60k | NOF-127 正式 |
| 独立 SSD 对照 | 2（node3 A + node4 B） | **22（11/target）** | 1 | **22** | 128KiB | 60k；每 key 32 child；每 PSegment 注册 512GiB | 第五阶段 RAID vs 独立 SSD |
| RAID 对照臂 | 2（node3 A + node4 B） | 2（1/target） | 1 | 2 | 128KiB | 60k；每 key 32 child；RAID0 strip256KiB | 第五阶段同口径对照 |

> 注：NOF-116/117 的双 target 用 50GiB/member（逻辑 100GiB）；NOF-127 正式用 256GiB/member（逻辑 512GiB）。60k/50G 阶段曾出现 3 个 vsegment（NOF-123），一整块 256GiB 后回到 1 个 vsegment。

---

## 2. 优化点总表

| 阶段 / 时间 | 优化点 | 类型 | 做了什么 | 效果 | 提交 |
|---|---|---|---|---|---|
| Phase 4 / 2026-11-26 | **双 target（member_count=2）** | 环境/拓扑 | 2 targets（node3 A + node4 B）；2 PSegments（1/target）；1 vsegment；member_count=2；stripe=2MiB；4MiB key 拆 2×2MiB child | 单 target 2.03× → NOF-116 1.215/1.109/1.058× → NOF-117 1.077/1.10× → NOF-124/126 达 parity | **否**（环境） |
| Phase 4 / 2026-11-26 | **一整块 extent=256GiB/member** | 配置 | 60k 全部装进 1 个 vsegment，逻辑 512GiB | 写入 60,000/0 failed；vsegments 全程 1；无 13–31MB full-state；读 extent 无显著影响 | **否**（配置） |
| Phase 4 / 2026-11-26 | **etcd `--max-request-bytes=64MiB`** | 环境 | 解决 13.3MB full-state 超过默认 2MiB 的 ResourceExhausted | `ResourceExhausted` 12,588→0；后续 60k 写入 60,000/0 | **否**（环境） |
| Phase 4 / 2026-11-30 | **capsule 必须 URMA** | 传输配置 | 对比 urma/tcp；tcp 在 128K 下显著劣化 | tcp 全面劣于 urma，且随拆细放大；正式环境固定 URMA | **否**（配置） |
| Phase 5 / 2026-12-01~02 | **独立 SSD / 去 RAID 化** | 环境/拓扑 | 2 targets；独立 SSD：22 PSegments（11/target）、1 vsegment、member_count=22、stripe=128KiB；RAID 对照：2 PSegments、member_count=2、stripe=128KiB | 同口径 482.51 vs 563.63µs，**−14.4%**（方向性，跨 11.5h） | **否**（环境；未定案） |
| Phase 6 / 2026-12-02~03 | **客户端完成等待 v2.2** | **Mooncake 代码** | `cv_.wait + notify_all` → `completion_ready_` release/acquire 忙等；timing 内联；`alignas(64)` | 关 DIAG 配对中位 **6.49µs**（5/5）；trace roundtrip 不变（−0.14µs） | **是 → PR #2** |
| Phase 4~6 | v3/v4 打点 | 测量 | 九段时间戳、`MC_NOF_WAIT_BREAKDOWN` | 定位收益、说明 worker/get_result 不是瓶颈 | **否**（测量） |
| Phase 2~4 | E0/E1、capsule、chunk/stripe/qpair 诊断 | 诊断 | plain NoF；1 target B；null bdev；400/60k；4MiB 单包；chunk 64K/128K、q1/q4、stripe 2/4MiB | 确认 chunk/stripe/qpair 不是杠杆；capsule 必须 URMA；4MB target 主体是 data push | **否**（诊断） |

> 关键条件（targets / PSegments / vsegment 数 / member_count / stripe / extent）见 1.1 与 3.x 的“关键条件”。

---

## 3. 逐项说明

### 3.1 双 target（member_count=2）

**问题**

单 target 下 vsegment 仍比 plain 慢约 **2.03×**；target W9 vseg ~250µs vs plain ~120µs，差距在 target 执行段/数据推送。

**关键条件**

- 单 target 基线：1 target B、1 PSegment、1 vsegment、member_count=1；
- 双 target：2 targets（node3 A + node4 B）、2 PSegments（1/target）、1 vsegment、member_count=2、stripe=2MiB、每 key 2 child（2MiB）；
- NOF-116/117：extent=50GiB/member（逻辑 100GiB）；NOF-127：extent=256GiB/member（逻辑 512GiB）；
- plain：1 target B；vsegment 1 个；NOF-116/117 为 400 keys，NOF-127 为 60k。

**做法**

- node3 起 target A，node4 起 target B；
- 4MiB key 拆成 2×2MiB child，跨两个 target；
- vsegment `member_count=2`、`stripe=2MiB`；
- plain 只用 node4 target B，保持对照。

**效果**

| 阶段 | 结果 |
|---|---|
| NOF-116 双 target 初测 | vseg 1.215× / 1.109× / 1.058×（均值/中位/最好），未达 parity |
| NOF-117 chunk 64K 对照 | P50 1.077×、中位约 1.10×，chunk 不是主因 |
| NOF-124 | vseg P50 246.32 vs plain 255.06µs（0.966×），Avg/P90 也 ≤1.05；parity 达成；P99 1.317× |
| NOF-127 正式 | P50 1.034×、Avg 1.040×、P90 1.046×、P99 1.371× |

**结论**

双 target 是 parity 的关键；它分摊了两个 child 的 target push/数据推送，不是客户端代码优化。

---

### 3.2 一整块 extent=256GiB/member

**问题**

50G/3vseg 写入 60k 时创建第 2 个 vsegment，full-state 13–31MB，etcd 事务超限；写侧不稳定。

**关键条件**

- 2 targets；2 PSegments（1/target）；1 vsegment；member_count=2；stripe=2MiB；extent=256GiB/member；逻辑 512GiB；60k × 4MiB；不改码、不重启 target/etcd。

**做法**

- 60k × 4MiB = 234.375GiB；
- 用 extent=256GiB/member（逻辑 512GiB），一个 vsegment 装下全部；
- 不改码、不重启 target/etcd。

**效果**

- 写入 60,000/0 failed；
- vsegments 全程 1，`VSegment created`=1；
- value_max 9,087B，无 13–31MB full-state；
- 读侧 extent 256G vs 50G 无显著差异（NOF-126），读默认仍可用 50G/3vseg 历史配置。

**结论**

写侧优化，配置项，不是代码。

---

### 3.3 etcd `--max-request-bytes=64MiB`

**问题**

vsegment full-state 约 13.3MB，超过 etcd 默认 2,097,152B，`ResourceExhausted`；批大小 1024→64 无效，因为 full-state 是一条 OpLogEntry。

**关键条件**

- master+etcd node4；2 targets；NOF-123 为 50GiB/member，60k 时 vsegments=3；etcd 默认 2MiB → 64MiB；full-state 13.3MB。

**做法**

- 重启 etcd，加 `--max-request-bytes=67108864`（64MiB）；
- 不动 target；新 cluster 重写 60k。

**效果**

- ResourceExhausted 12,588→0；
- 13.3MB full-state 落盘；
- vsegments 1→3（NOF-123），后续一整块配置下 vsegments=1；
- 60k 写入最终 60,000/0。

**结论**

环境/配置，不是代码。

---

### 3.4 capsule 必须 URMA

**问题**

NOF-163 的 60k 全梯度异常；NOF-164 判定为 capsule urma；对比 tcp 臂。

**关键条件**

- plain NoF；1 target B（node4）；null bdev；60k × 4MiB；4M→128K；trace20；E0/E1；capsule tcp vs urma；不是 vsegment。

**效果**

- tcp 全面劣于 urma，且随拆细放大：
  - 4M roundtrip E0 135.85 vs 94.16；
  - 128K E0 403.32 vs 129.28；
  - target parse capsule 3.66 vs 0.16µs，send rsp 6.18 vs 0.13µs；
- NOF-165/166 96 遍复测，tcp 劣化稳定复现；
- 正式环境固定 URMA。

**结论**

传输选择/配置，不是代码；正式 NOF-127 不变。

---

### 3.5 独立 SSD / 去 RAID 化

**测试条件（两臂共同）**

- 拓扑：node2 客户端 + node3 target A + node4 target B，共 **2 个 target**；
- 数据：60,000 × 4MiB；T1/batch1；sequential；warmup=128；qpairs=4；verify=false；
- vsegment：**1 个 vsegment**；`stripe=128KiB`；`io_alignment=4096`；chunk=128KiB；
- 每 key：**32 个 child（128KiB）**，每 child 1 个 NoF IO，每 key 32 IO；
- EID：客户端 E1 + target E0；6 轮读；慢轮判据 `dur>40s`，两模式对称剔除。

**RAID 模式（对照臂）**

- 每节点：11 盘 → RAID0（strip 256KiB）→ 1 个 namespace（nsid=1）；
- 注册：2 targets × 1 PSegment = **2 个 PSegment**；
- vsegment：**member_count=2**；
- 32 个 child 轮转给 2 个 member，各 16 个；
- `nof_register` 每个 target 1 次，共 2 次。

**独立 SSD 模式**

- 每节点：11 盘 → 11 个 namespace（nsid=1~11）；
- 注册：2 targets × 11 PSegment = **22 个 PSegment**；
- 每个 PSegment 注册 512GiB；
- vsegment：**member_count=22**；
- 32 个 child 轮转给 22 个 member：前 10 个各 2 个，后 12 个各 1 个；
- `nof_register` 22 次，反注册也是 22 次。

**结果**

| 模式 | 6 轮 P50 均值 | 剔除慢轮后 | spread | 说明 |
|---|---:|---:|---:|---|
| RAID 模式 | 596.63µs | **563.63µs** | 1.25% | r2、r5 慢轮 |
| 独立 SSD 模式 | 498.01µs | **482.51µs** | 6.28% | r6 慢轮 |

- 剔除慢轮后独立 SSD 低 **14.39%**；
- 两次独立会话一致：NOF-179 −14.68%，本轮 −14.39%，差 0.29pp；
- 最差轮对最差轮，独立 SSD 仍快 11%；
- 但两臂相隔约 11.5h（独立 SSD 12/1 21:49，RAID 12/2 09:29），属**方向性结论**，不是精确定稿值。

**关键 caveat（必须一起说）**

- 两模式都被强制成 **32 child / 32 task**，目的是隔离“RAID 层有无”这个变量；
- RAID 模式因此不在自己的最优配置：同一 RAID0 结构下，`stripe=2MiB` / 2 child 的 P50 是 **224.96µs**，远快于独立 SSD 的 482.51µs；
- 所以 −14.4% 回答的是“**去掉 RAID 层本身带来多少差异**”，不是“实际部署哪种更快”；
- 独立 SSD 为了用满 22 块盘，必须切成 32 个 task，task 数从 2 增到 32 本身约 +380µs（2.7 倍）。

**代价**

- 每次 target 重启后要等 **26–65s** 才能 attach；
- 22 次注册 / 22 次反注册，任一 nsid 配错都会导致 vsegment 创建失败；
- 节点间不均：32 child 分给 22 member，若顺序不交错，node3 拿 21 个、node4 拿 11 个（约 2:1）。

**代码/配置**

- 零代码改动；
- SPDK `target_nvme_takeover.sh`：加 `-R 256` 是 RAID0，不加 `-R` 是每盘一个 namespace；
- 客户端支持 nsid≠1 已由 NOF-167 验证；
- vsegment 成员上限就是 PSegment 数，22 个可以组成 `member_count=22`。

**结论**

环境/拓扑优化，不是代码；要精确定稿需同一时段双臂复测。

---

### 3.6 客户端完成等待 v2.2

**问题**

4MiB plain 读的 `completion_wait` 里，`cv_.wait + notify_all` 的 futex/调度唤醒约 5µs；worker 侧还有 `make_unique` 堆分配。

**关键条件**

- plain 4MiB E1；10k keys；null bdev；1 target node4；T1；warmup128；qpairs4；DIAG/trace 关；v2.2 +101/−9；CV vs 忙等 5 对。

**做法**

- 文件：`mooncake-store/include/transfer_task.h`，+101/−9；
- worker：`completion_ready_.store(release)` 发布；
- caller：`completion_ready_.load(acquire)` 忙等；
- timing 改内联 POD；`alignas(64)` 防 false sharing；
- `MC_NOF_POLL_USE_CV=1` 回退旧路径。

**效果**

- 关 DIAG 配对中位 **6.49µs**（5/5）；
- DIAG-only：`completion_wait` −6.30/−6.34µs，`read_us` 净 −5.50/−5.57µs；
- trace：多等 −2.96~−4.56µs，roundtrip 不变（−0.14µs）；
- v4 九段：收益 100% 在 caller 侧 `publish_to_observe`；worker 两段、`get_result` 均 ~0。

**提交**

- PR #2：https://github.com/LeeJace993/Mooncake/pull/2
- 目标：`mooncake-vesegment`
- 状态：OPEN / MERGEABLE，+101/−9，1 file。
- v3/v4 打点不提交。

---

### 3.7 诊断结论（不是优化，但决定了优化方向）

**关键条件**：plain NoF；1 target B；null bdev；400 keys（NOF-153）/60k（NOF-161/162）；4MiB 单包（chunk 4MiB/max_io 8MiB）；E0/E1；trace20。

- 单 target 下 vsegment 2.03×，target W9 vseg 明显高于 plain；
- 4MB 单包 target TOTAL 主体是 **data push / C2H**，不是 bdev；
- E0/E1 的 18% 差额 100% 在 target push JFC；
- chunk 64K/128K、stripe 2/4MiB、qpair q1/q4、extent 50G/256G 都不是能消除差距的杠杆；
- 因此选择 **双 target** 分摊 target push，而不是继续改 vsegment 逻辑代码。

---

## 4. 最终正式结果（NOF-127）

环境：vsegment 一整块 256GiB/member、双 target A/B；plain 单 target B；60k × 4MiB；T1；warmup128；qpairs4；verify=false；DIAG 关；每臂 6 轮。

| 指标 | vsegment | plain | 比值 |
|---|---:|---:|---:|
| P50 | 257.01µs | 248.51µs | **1.034×** |
| Avg | 264.39µs | 254.14µs | **1.040×** |
| P90 | 268.55µs | 256.80µs | **1.046×** |
| P99 | 376.69µs | 274.85µs | **1.371×** |

- P50/Avg/P90 ≤1.05 ⇒ **parity 达成**；
- P99 1.371× 未达，长尾未解决；
- 写入 60,000/0 failed；12/12 读 failed=0；
- target W9：vseg 39.19/39.22µs vs plain 44.17–44.22µs（vseg 单 IO 更快），剩余在客户端聚合/两跳。

---

## 5. 关键结果补充

### 5.1 E0 / E1：差距在 target URMA completion push

E0/E1 是客户端 `SPDK_URMA_EID_INDEX=0/1` 的两个 EID 臂；target 保持 EID0。以下用 **4MiB 单包 + null bdev** 把干扰降到最低；这是诊断口径，不代表正式 NOF-127。

**关键条件**：plain NoF；1 target B（node4）；null bdev；400 keys（NOF-153）或 60k（NOF-161）；4MiB 单包（chunk 4MiB / max_io 8MiB）；T1；qpairs4；E0/E1；diag-on 或 trace20。

**NOF-153 / 4MiB 单包（400 keys，diag-on）**

| 项 | E0 | E1 | E0−E1 |
|---|---:|---:|---:|
| target TOTAL（parse→rsp） | 88.6µs/IO | 33.4µs/IO | **+55.2** |
| push JFC wait（C2H） | 86.9 | 31.7 | **+55.2（100%）** |
| W9 exec→cpl（null） | 0.91 | 0.78 | +0.13 |
| W4a parse | 0.20 | 0.20 | ~0 |
| W7 post WR | 0.21 | 0.20 | ~0 |
| W10 send rsp | 0.32 | 0.33 | −0.01 |

- E0/E1 的差 **100% 在 target 侧 URMA completion push（push JFC wait）**；
- 客户端 query 两侧均 109µs；`wait − drain` 残差 22/23µs；客户端逻辑没有解释这 55µs；
- `completion_wait` 121 vs 66、`poll_calls` 187 vs 74 是 target push 快的结果，不是原因；
- 端到端 P50：diag-on **249.4 / 203.5µs（0.816）**；diag-off **219.4 / 179.3µs（0.817）**。

**NOF-161 / 60k + 4M + trace20**

| 项 | E0 | E1 |
|---|---:|---:|
| target TOTAL | 88.0µs/IO | 32.5µs/IO |
| push JFC | 86.8 | 31.3 |
| trace rx→data_cpl | 88.04 | 32.55 |
| data_us | 86 | 31 |
| outside_us | 7 | 7 |
| bdev_us | 0.33 | 0.33 |
| client P50（trace-on） | 254.7µs | 188.3µs |

- trace-on 比 trace-off 高 +16.6/+12.0µs，属 trace 税；
- 结论：**E1 的 18% 优势在 target/URMA push，不在 Mooncake 客户端、不在 SSD、不在 W9**；Mooncake 无法优化，E1 是部署/URMA 侧旋钮。

---

### 5.2 4MiB 单包与 roundtrip

**4MiB 单包成立**

**关键条件**：plain NoF；1 target B；null bdev；400 keys（NOF-153）/60k（NOF-162）；chunk 4MiB；max_io 8MiB；T1；qpairs4；E0/E1；trace20。

- 400 keys 写：`write_ops=400`、`write_bytes=1,677,721,600=400×4MiB`；
- 读每遍 `read_ops≈528`（400 keys + 128 warmup），没有 12,800（32×400）；
- 客户端 `sub_ios=1 / blocks=8192`；target `capsule splits=0`；
- `MC_NOF_SUBMIT_CHUNK_BYTES=4194304` + `SPDK_URMA_MAX_IO_SIZE=8388608`。

**roundtrip 实测（NOF-162，60k，4M，trace20）**

| 项 | E0 | E1 | Δ |
|---|---:|---:|---:|
| roundtrip p50 | **95.00µs** | **39.00µs** | −56.00 |
| roundtrip mean | 94.74 | 38.71 | −56.03 |
| target_us | 88.00 | 32.00 | −56.00 |
| outside_us | 7.00 | 7.00 | 0 |
| `roundtrip − target − outside` | **0.00** | **0.00** | 0 |

- 三遍各自 E0 95 / E1 39，无离群；p50≈p90，4MB 单 IO 几乎无长尾；
- 客户端 `read_us` 150/80；`completion_wait` 132/68；P50 254.7/188.3；
- `read_us − roundtrip` 55/41，是 NoF prepare/submit/unattributed 等客户端本地开销；
- 客户端 P50 抖动来自 `wait 132/68`，不是 IO 本身。

---

### 5.3 拆包梯度：target 单 IO 变快，但每 key 串行累加变慢

**NOF-155 / NOF-158**

**关键条件**：plain NoF；1 target B；null bdev；60k × 4MiB；T1；trace20；4M/2M/1M/512K/256K/128K；E0/E1；128K 时每 key 32 IO。

| 指标 | 4M（单包） | 128K（32 IO/key） | 结论 |
|---|---:|---:|---|
| target 单 IO E0 | 88.6µs | 37.5µs | 单 IO 变快 |
| target 单 IO E1 | 33.4µs | 26.9µs | 单 IO 变快 |
| 每 key target 串行累加 E0 | 88.6µs | **1200.8µs** | 13.7× |
| 每 key target 串行累加 E1 | 33.4µs | **861.5µs** | 25.8× |
| 端到端 P50 E0 | 231.7µs | 258.5µs | 不降反升 |
| 端到端 P50 E1 | 181.2µs | 241.1µs | 不降反升 |

- 5/6 尺寸复现 400-key 结论；512K E1 的 NOF-158 异常（49.0µs）在 NOF-159 回到 16.7µs，已撤回“512K 尺寸异常”；
- **4M 单包是 T1 最优**；128K/32 IO 在偏差端，拆细不是 T1 优化；
- 128K 下 target 单 IO E1 仍更快，但客户端 P50 会反转（排队/聚合），不能用 target 单 IO 代替端到端。

---

### 5.4 TCP vs URMA：capsule 必须 URMA

**关键条件**：plain NoF；1 target B（node4）；null bdev；60k × 4MiB；trace20；4M→128K；E0/E1；capsule tcp vs urma；不是 vsegment。

**roundtrip mean（NOF-164）**

| 尺寸 | tcp E0 | urma E0 | ΔE0 | tcp E1 | urma E1 | ΔE1 |
|---|---:|---:|---:|---:|---:|---:|
| 4M | 135.85 | 94.16 | **+41.69** | 79.45 | 38.72 | **+40.73** |
| 512K | 246.32 | 106.62 | +139.70 | 193.10 | 53.35 | +139.75 |
| 128K | **403.32** | **129.28** | **+274.04** | **442.60** | **94.91** | **+347.69** |

**outside（NOF-166，4/4 版，µs/IO mean）**

| 尺寸 | E0 tcp | E0 urma | ΔE0 | E1 tcp | E1 urma | ΔE1 |
|---|---:|---:|---:|---:|---:|---:|
| 4M | 40.75 | 7.00 | **+33.75** | 43.00 | 6.75 | **+36.25** |
| 512K | 216.00 | 61.00 | +155.00 | 170.25 | 38.25 | +132.00 |
| 128K | 329.00 | 100.00 | **+229.00** | 324.75 | 84.00 | **+240.75** |

- target 侧也恶化：parse capsule **3.66 vs 0.16µs（22.9×）**、send rsp **6.18 vs 0.13µs（47.5×）**；parse+rsp 占 **29.8% vs 1.8%**；
- 端到端 P50：128K E0 **697.5 vs 342.9**、E1 **802.1 vs 304.1**；
- NOF-165 96 遍复测：tcp 劣化稳定，4M +36.48/+41.18、128K +293.89/+303.01；tcp 下 128K E1 反而慢于 E0，EID 对比失效；
- **工程结论：本环境/该 SPDK 构建下 capsule 必须 URMA**；正式 NOF-127 不变。

---

### 5.5 最终 read_us 拆解

**关键条件**：plain 4MiB E1；10k keys；null bdev；1 target；T1；warmup128；qpairs4；clean=DIAG/trace 关；trace=NOF-204；v4=NOF-209/210（DIAG 关，九段打点）。

#### Clean 口径（NOF-202，DIAG/trace 关，10k）

| 臂 | read_us 中位 |
|---|---:|
| CV | 58.35µs |
| 忙等 v2.2 | 51.79µs |
| 配对中位差 | **6.49µs（5/5）** |

#### trace 口径（NOF-204，3 对，trace 开）

```text
CV
read_us 76.81
├─ completion_wait 61.76
│   ├─ roundtrip 39.19
│   └─ 多等 22.57
├─ read_unattributed 8.27
├─ nof_submit 3.32
└─ nof_prepare 3.46

忙等 v2.2
read_us 74.21
├─ completion_wait 57.53
│   ├─ roundtrip 39.52
│   └─ 多等 18.01
├─ read_unattributed 9.39
├─ nof_submit 4.03
└─ nof_prepare 3.26
```

- trace 会把 read_us 抬高约 18–22µs，只用于结构；
- roundtrip 两臂中位差 −0.14µs，补丁不动传输层。

#### v4 口径（NOF-209/210，10k，DIAG 关，九段打点）

```text
CV
read_us 61.03
├─ wait 外 11.05（prepare + submit + unattr）
└─ full_total 49.98
    ├─ first_submit_to_callback 38.00
    └─ wait 非传输 11.98
        ├─ wait_to_dequeue 2.90
        ├─ dequeue_to_first_submit 1.62
        ├─ publish_to_observe 4.81   ← 唤醒②
        ├─ 亚 µs 0.01
        └─ 截断 2.64

忙等 v2.2
read_us 59.28
├─ wait 外 12.89
└─ full_total 46.39
    ├─ first_submit_to_callback 37.82
    └─ wait 非传输 8.57
        ├─ wait_to_dequeue 4.11
        ├─ dequeue_to_first_submit 2.09
        ├─ publish_to_observe 0.01
        ├─ 亚 µs 0.00
        └─ 截断 2.36
```

- v4 收益稳定项：`publish_to_observe` CV 4.81 → 忙等 0.01（配对 +5.06，3/3）；
- worker `cb_prepare`/`set_completed`、`get_result` 六遍全 ~0，不是瓶颈；
- v4 绝对值含插桩税，不能当 clean；clean 收益仍用 6.49µs。

#### 历史 70.13 树（NOF-187，仅历史）

```text
read_us 70.13
├─ completion_wait 56.61
│   ├─ roundtrip 38.72
│   └─ 多等 17.89   ← 整个 wait−roundtrip 桶，不是纯唤醒
├─ read_unattributed 8.16
├─ nof_submit 2.91
└─ nof_prepare 2.45
```

- 这棵树的 roundtrip 38.72 是跨 trace 口径历史值，不是 NOF-187 当次实测；`17.89` 不是纯唤醒，**不能当最终同口径拆解**。

---

### 5.6 其他关键结果

| 结果 | 内容 |
|---|---|
| 单 target → 双 target | 单 target 2.03×；双 target NOF-116 1.215/1.109/1.058×；NOF-117 1.077/1.10×；NOF-124 0.966×（P99 1.317×）；NOF-127 正式 1.034/1.040/1.046/1.371× |
| 400-key 2× 不复现 | NOF-135/136：V400/P400 Avg 1.003×、P50 0.980×、P90 0.960×、P99 1.020×；旧 2× 来自旧 target 2142228 + 64MiB×25 vseg，不是 400-key 规模 |
| q1 不采用 | V1 1.028× vs V4 1.041×，q1 只快 0.7–1.2%，小于轮间 spread；P99 1.345×，正式保持 q4 |
| 轮间波动 | NOF-129 vsegment 10 轮 spread 12.7%、P99 30.8% >10%，仅诊断；NOF-130 同环境 plain 252.08 vs vseg 260.59 = 1.034×；target W9 vseg 39.6 vs plain 47.6，差距在客户端聚合/路径 |
| P99 长尾 | NOF-127 P99 1.371×，属结构性；当前约束下无合法旋钮，未解决 |
| 独立 SSD | 482.51 vs 563.63µs，−14.4% 方向性；未定案、未提交 |

---

## 6. 代码 / 环境 / 补丁清单

| 类别 | 内容 | 是否提交 |
|---|---|---|
| 生产代码 | v2.2 客户端完成等待，`transfer_task.h` +101/−9 | **是，PR #2** |
| 测量代码 | v3/v4 九段打点、`MC_NOF_WAIT_BREAKDOWN` | 否 |
| 环境 | 双 target node3+node4、member_count=2 | 否 |
| 配置 | extent=256GiB/member、stripe=2MiB、partitions=1 | 否 |
| 环境 | etcd `--max-request-bytes=67108864` | 否 |
| 配置 | capsule URMA | 否 |
| 实验 | 独立 SSD/去 RAID（22 PSegment） | 否（未定案） |
| SPDK | 测试机 SPDK 3 文件 +285/−1（NoF/URMA 基础） | 独立任务，未提交 |

---

## 7. 未提交 / 实验 / 负面试点

- 单 target：2.03×，已放弃；
- chunk 64K/128K：不能消除差距；
- stripe 2/4MiB：不能消除差距；
- qpair q1 vs q4：q1 只快 0.7–1.2%，不显著，保持 q4；
- extent 256G vs 50G：读无显著影响；256G 作为写侧可选；
- 400/2000-key 口径：历史对照，不再使用；
- P99/Max 长尾：未解决；
- 独立 SSD：−14.4% 方向性，未定案；
- SPDK 基础改动：独立任务，不在 PR #2。

---

## 8. 参考文档

- `HANDOVER.md`（NOF-001~213 任务书/回执）
- `工作汇总.md`（结论登记表、阶段收口）
- `接手以来重要结果.md`
- `第四阶段_node234/README.md`、`第四阶段关键结果汇报_2026-11-27.md`
- `第四阶段_node234/NOF161_4M_trace20_2026-11-28.md`
- `第四阶段_node234/NOF162_roundtrip_us_4M_2026-11-30.md`
- `第四阶段_node234/NOF164_capsule_urma_tcp_2026-11-30.md`
- `第四阶段_node234/NOF166_nof165_outside_2026-11-30.md`
- `第五阶段_独立ssd方案/汇报_独立SSD模式vsRAID模式_2026-12-02.md`
- `第六阶段_客户端开销优化/汇报_客户端开销优化进展_2026-12-04.md`
- `第六阶段_客户端开销优化/分析_4MiB客户端残差完全拆解_2026-12-02.md`
- `第六阶段_客户端开销优化/说明_从key到IO的切分链路与线程模型_2026-12-03.md`
